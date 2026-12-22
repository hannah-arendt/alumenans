"""Personal data in a transcript: what the program finds, as hints.

The detectors of a language look at the text of one turn and say which
characters look like a name, a place, a contact and so on. `claims` lays
what they return over the words; the policy, `findings`, turns the claims
into findings, at most one on any word.

    transcript ──▶ detectors ──▶ claims ──▶ policy ──▶ findings

Findings are computed from the transcript and never stored. What the
person decides about them is in the interview value
(`alumenans.document.interview`); `open_findings` lays the two together.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from alumenans.detection.detectors import Detector, DetectorsError
from alumenans.document.interview import PERSONAL_DATA, Interview
from alumenans.i18n import t
from alumenans.document.transcript import Span, Transcript, span_words, words_in_range
from alumenans.languages import Language
from alumenans.text import bare

REPEAT = "repeat"
POLICY = "policy"

# Shorter wordings give false repeats: a two-letter name turns up as an
# ordinary word.
SHORTEST_REPEAT = 3

@dataclass(frozen=True, slots=True)
class Evidence:
    """A claim that some words are personal data. A finding is the
    evidence of the policy."""

    # Whole words, inside one turn.
    span: Span
    # "person", "org", "place", "contact", "age", "birth". A place may say
    # its kind: "place:city".
    category: str
    # The name of a detector, REPEAT or POLICY.
    source: str
    # From 0 to 1: how sure the source is. A detector that cannot say is
    # taken to be sure, so a higher score alone must not win. Below 0, a
    # detector speaks against: these words are not of this category.
    score: float = 1.0
    # What this rests on. Empty for a detector.
    because: tuple[Evidence, ...] = ()


def detect(transcript: Transcript, language: Language) -> list[Evidence]:
    """Everything in the transcript that looks like personal data, in the
    order of the text. No two findings share a word.

    Loads the detectors of the language first, which takes a few seconds
    the first time. Raises DetectorsError if one of them does not load."""

    detectors = [detector for detector in language.detectors if detector.available]
    for detector in detectors:
        if detector.load:
            try:
                detector.load()
            except Exception as error:
                reason = str(error)[:300] or type(error).__name__
                raise DetectorsError(t("detection.load_failed", error=reason)) from error
    return findings(claims(transcript, detectors), transcript)


def claims(transcript: Transcript, detectors: Iterable[Detector]) -> list[Evidence]:
    """What the detectors say of each turn, on whole words. A detector
    that says the same of the same words twice is heard once."""

    detectors = tuple(detectors)
    found: dict[tuple, Evidence] = {}
    for turn in transcript.turns:
        for detector in detectors:
            for item in detector.read(turn.text):
                first, count = words_in_range(turn, item.start, item.stop)
                if not count:
                    continue
                span = (turn.words[first].id, turn.words[first + count - 1].id)
                said = found.get((span, item.category, detector.name))
                if said is None or abs(item.score) > abs(said.score):
                    found[span, item.category, detector.name] = Evidence(
                        span, item.category, detector.name, item.score
                    )
    return list(found.values())


def findings(claims: Iterable[Evidence], transcript: Transcript) -> list[Evidence]:
    """The policy: at most one finding on any word, in the order of the
    text.

    Claims on the same words are one candidate, of the category with the
    most score behind it, those that speak against it counted in; a
    category with nothing left behind it is no candidate. Of two candidates
    that share a word the longer is kept. A wording found once is a finding
    wherever it occurs."""

    def place(span: Span) -> tuple[int, int, int]:
        turn, first = transcript.positions[span[0]]
        return turn, first, transcript.positions[span[1]][1]

    together: dict[Span, list[Evidence]] = {}
    for claim in claims:
        together.setdefault(claim.span, []).append(claim)

    candidates = []
    for span, same_words in together.items():
        support: dict[str, float] = {}
        for claim in same_words:
            support[_base(claim.category)] = support.get(_base(claim.category), 0.0) + claim.score
        # The categories something speaks for. On a tie, the one claimed first.
        claimed = dict.fromkeys(_base(claim.category) for claim in same_words if claim.score > 0)
        category = max(claimed, key=support.get, default=None)
        if category is None or support[category] <= 0:
            continue
        because = tuple(claim for claim in same_words if _base(claim.category) == category)
        candidates.append(
            Evidence(
                span,
                # With its kind, if a claim names one.
                max((claim.category for claim in because if claim.score > 0), key=len),
                POLICY,
                max(claim.score for claim in because),
                because,
            )
        )

    def length(candidate: Evidence) -> int:
        _, first, last = place(candidate.span)
        return last - first + 1

    kept: dict[tuple[int, int], Evidence] = {}
    for candidate in sorted(candidates, key=lambda item: (-length(item), -item.score, place(item.span))):
        turn, first, last = place(candidate.span)
        words = [(turn, index) for index in range(first, last + 1)]
        if not any(word in kept for word in words):
            kept.update(dict.fromkeys(words, candidate))
    found = sorted(set(kept.values()), key=lambda finding: place(finding.span))
    return sorted(found + _repeats(transcript, found, kept), key=lambda finding: place(finding.span))


def open_findings(interview: Interview, findings: list[Evidence]) -> list[Evidence]:
    """The findings the person has not decided on: those with a word that
    lies neither in a mention nor under a "not personal data"."""

    transcript = interview.transcript
    decided = [mention.span for mention in interview.mentions]
    decided += [
        dismissal.span for dismissal in interview.dismissals if dismissal.of == PERSONAL_DATA
    ]
    settled = {word.id for span in decided for word in span_words(transcript, span)}
    return [
        finding
        for finding in findings
        if any(word.id not in settled for word in span_words(transcript, finding.span))
    ]


def _base(category: str) -> str:
    """The category without its kind: "place:city" → "place"."""

    return category.split(":")[0]


def _repeats(transcript: Transcript, found: list[Evidence], taken: Iterable[tuple[int, int]]) -> list[Evidence]:
    """A wording found once is a finding wherever the same words occur,
    letter for letter, in any turn; `taken` are the words (turn, index)
    that have a finding already.

    The recognizers decide sentence by sentence and may see a name in one
    place and miss it in another. Other forms of the name are not looked
    for here: grouping brings those together. A repeat takes its category
    from the first finding with that wording."""

    samples: dict[tuple[str, ...], Evidence] = {}
    for finding in found:
        wording = tuple(bare(word.text) for word in span_words(transcript, finding.span))
        if sum(map(len, wording)) >= SHORTEST_REPEAT:
            samples.setdefault(wording, finding)
    # By first word, the longer wordings first: a full name before its part.
    starting: dict[str, list[tuple[str, ...]]] = {}
    for wording in sorted(samples, key=len, reverse=True):
        starting.setdefault(wording[0], []).append(wording)

    taken = set(taken)
    repeats = []
    for place, turn in enumerate(transcript.turns):
        words = [bare(word.text) for word in turn.words]
        for first, word in enumerate(words):
            for wording in starting.get(word, ()):
                last = first + len(wording) - 1
                here = {(place, index) for index in range(first, last + 1)}
                if tuple(words[first : last + 1]) != wording or taken & here:
                    continue
                sample = samples[wording]
                span = (turn.words[first].id, turn.words[last].id)
                repeat = Evidence(span, sample.category, REPEAT, sample.score, (sample,))
                repeats.append(Evidence(span, sample.category, POLICY, sample.score, (repeat,)))
                taken |= here
    return repeats
