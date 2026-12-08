"""Personal data in a transcript: what the program finds, as hints.

Readers look at the text of one turn and say which characters look like a
name, a place, a contact and so on. `claims` lays what they return over
the words; the policy, `findings`, turns the claims into findings, at most
one on any word.

    transcript ──▶ readers ──▶ claims ──┐
                                        ├──▶ policy ──▶ findings
                           dictionary ──┘

Findings are computed from the transcript and never stored. What the
person decides about them is in the interview value
(`alumenans.document.interview`); `open_findings` lays the two together.
`docs/local/DETECTION-POLICY.md` has the design and the measurement
behind the policy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from alumenans.detection.curated import curated_spans
from alumenans.detection.filters import can_be_a_name
from alumenans.detection.models import MODEL_STATE
from alumenans.detection.patterns import contact_spans
from alumenans.detection.spans import gliner_spans, natasha_spans
from alumenans.document.interview import PERSONAL_DATA, Interview
from alumenans.document.transcript import Span, Transcript, span_words, words_in_range
from alumenans.text import bare

REPEAT = "repeat"
POLICY = "policy"

# Shorter wordings give false repeats: a two-letter name turns up as an
# ordinary word.
SHORTEST_REPEAT = 3

# Text in; character ranges out, each {"start", "stop", "cat", "by"} and,
# if the reader has one, a "score".
Reader = Callable[[str], list[dict]]


@dataclass(frozen=True, slots=True)
class Evidence:
    """A claim that some words are personal data. A finding is the
    evidence of the policy."""

    # Whole words, inside one turn.
    span: Span
    # "person", "org", "place", "contact", "age", "birth". A place may say
    # its kind: "place:city".
    category: str
    # The name of a reader, REPEAT or POLICY.
    source: str
    # From 0 to 1: how sure the source is. A reader that cannot say is
    # taken to be sure, so a higher score alone must not win.
    score: float = 1.0
    # What this rests on. Empty for a reader.
    because: tuple[Evidence, ...] = ()


def available_readers() -> tuple[Reader, ...]:
    """The readers there are; GLiNER only when its model is loaded."""

    ready = MODEL_STATE.get("gliner") == "ready"
    return (contact_spans, natasha_spans, curated_spans) + ((gliner_spans,) if ready else ())


def detect(transcript: Transcript, readers: Iterable[Reader] | None = None) -> list[Evidence]:
    """Everything in the transcript that looks like personal data, in the
    order of the text. No two findings share a word."""

    if readers is None:
        readers = available_readers()
    return findings(claims(transcript, readers), transcript)


def claims(transcript: Transcript, readers: Iterable[Reader]) -> list[Evidence]:
    """What the readers see in each turn, on whole words. A reader that
    says the same of the same words twice is heard once."""

    readers = tuple(readers)
    found: dict[tuple, Evidence] = {}
    for turn in transcript.turns:
        for reader in readers:
            for item in reader(turn.text):
                first, count = words_in_range(turn, item["start"], item["stop"])
                if not count:
                    continue
                span = (turn.words[first].id, turn.words[first + count - 1].id)
                claim = Evidence(span, item["cat"], item["by"], item.get("score", 1.0))
                said = found.setdefault((span, claim.category, claim.source), claim)
                if claim.score > said.score:
                    found[span, claim.category, claim.source] = claim
    return list(found.values())


def findings(
    claims: Iterable[Evidence],
    transcript: Transcript,
    can_be_a_name: Callable[[str], bool] = can_be_a_name,
) -> list[Evidence]:
    """The policy: at most one finding on any word, in the order of the
    text.

    Claims on the same words are one candidate, of the category with the
    most score behind it. Of two candidates that share a word the longer
    is kept. A wording found once is a finding wherever it occurs."""

    def wording(span: Span) -> str:
        return " ".join(word.text for word in span_words(transcript, span))

    def place(span: Span) -> tuple[int, int, int]:
        turn, first = transcript.positions[span[0]]
        return turn, first, transcript.positions[span[1]][1]

    together: dict[Span, list[Evidence]] = {}
    for claim in claims:
        if _base(claim.category) in ("person", "place") and not can_be_a_name(wording(claim.span)):
            continue
        together.setdefault(claim.span, []).append(claim)

    candidates = []
    for span, same_words in together.items():
        support: dict[str, float] = {}
        for claim in same_words:
            support[_base(claim.category)] = support.get(_base(claim.category), 0.0) + claim.score
        # On a tie, the category claimed first.
        category = max(support, key=support.get)
        because = tuple(claim for claim in same_words if _base(claim.category) == category)
        candidates.append(
            Evidence(
                span,
                # With its kind, if a claim names one.
                max((claim.category for claim in because), key=len),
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
