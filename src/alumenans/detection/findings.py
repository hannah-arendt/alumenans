"""Personal data in a transcript: what the program finds, as hints.

A finding says that a run of words in one turn looks like a name, a place,
a contact and so on. Findings are computed from the transcript and never
stored. What the person decides about them is in the interview value
(`alumenans.document.interview`); `open_findings` lays the two together.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from alumenans.detection.curated import curated_spans
from alumenans.detection.filters import keep_entity_span
from alumenans.detection.models import MODEL_STATE
from alumenans.detection.patterns import contact_spans
from alumenans.detection.spans import gliner_spans, natasha_spans
from alumenans.document.interview import PERSONAL_DATA, Interview
from alumenans.document.transcript import Span, Transcript, Turn, bare, span_words, words_in_range

# The sources that read one turn's text, each returning character ranges.
# In this order: of two findings of the same length, the one from the
# earlier source is kept. GLiNER comes after these, when its model is loaded.
SOURCES = (
    contact_spans,
    natasha_spans,
    curated_spans,
)

# Shorter wordings give false repeats: a two-letter name turns up as an
# ordinary word.
SHORTEST_REPEAT = 3


@dataclass(frozen=True, slots=True)
class Finding:
    """These words look like personal data of this category."""

    span: Span
    # "person", "org", "place", "contact", "age", "birth". A place may say
    # its kind: "place:city".
    category: str
    source: str


def detect(transcript: Transcript) -> list[Finding]:
    """Everything in the transcript that looks like personal data, in the
    order of the text. No two findings share a word."""

    found = [_in_turn(turn) for turn in transcript.turns]
    _add_repeats(transcript, found)
    return [finding for turn_findings in found for _, _, finding in sorted(turn_findings)]


def open_findings(interview: Interview, findings: list[Finding]) -> list[Finding]:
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


# A finding with where it is in its turn: (first word, last word, finding).
_Placed = tuple[int, int, Finding]


def _in_turn(turn: Turn) -> list[_Placed]:
    """What the sources find in one turn, on whole words, overlaps resolved:
    the longer finding is kept, then the one from the earlier source. When
    another source found the same words and named the kind of the same
    category ("place:city" for "place"), the finding takes the kind."""

    text = turn.text
    candidates = []
    sources = SOURCES + ((gliner_spans,) if MODEL_STATE.get("gliner") == "ready" else ())
    for rank, source in enumerate(sources):
        for span in source(text):
            first, count = words_in_range(turn, span["start"], span["stop"])
            if not count or not keep_entity_span(text, span):
                continue
            finding = Finding(
                (turn.words[first].id, turn.words[first + count - 1].id),
                span["cat"],
                span["by"],
            )
            candidates.append((-count, rank, first, finding))
    kept: list[_Placed] = []
    for count, _, first, finding in sorted(candidates):
        last = first - count - 1
        if all(last < other_first or first > other_last for other_first, other_last, _ in kept):
            kept.append((first, last, finding))
            continue
        for index, (other_first, other_last, other) in enumerate(kept):
            if (other_first, other_last) == (first, last) and finding.category.startswith(
                other.category + ":"
            ):
                kept[index] = (first, last, replace(other, category=finding.category))
    return kept


def _add_repeats(transcript: Transcript, found: list[list[_Placed]]) -> None:
    """A wording found once is a finding wherever the same words occur,
    letter for letter, in any turn.

    The recognizers decide sentence by sentence and may see a name in one
    place and miss it in another. Other forms of the name are not looked
    for here: grouping brings those together. A repeat takes its category
    from the first finding with that wording."""

    samples: dict[tuple[str, ...], Finding] = {}
    for turn, placed in zip(transcript.turns, found):
        for first, last, finding in sorted(placed):
            wording = tuple(bare(word.text) for word in turn.words[first : last + 1])
            if sum(map(len, wording)) >= SHORTEST_REPEAT:
                samples.setdefault(wording, finding)
    # By first word, the longer wordings first: a full name before its part.
    starting: dict[str, list[tuple[str, ...]]] = {}
    for wording in sorted(samples, key=len, reverse=True):
        starting.setdefault(wording[0], []).append(wording)

    for turn, placed in zip(transcript.turns, found):
        words = [bare(word.text) for word in turn.words]
        taken = {index for first, last, _ in placed for index in range(first, last + 1)}
        for first, word in enumerate(words):
            for wording in starting.get(word, ()):
                last = first + len(wording) - 1
                if tuple(words[first : last + 1]) != wording:
                    continue
                if taken.isdisjoint(range(first, last + 1)):
                    sample = samples[wording]
                    span = (turn.words[first].id, turn.words[last].id)
                    placed.append(
                        (first, last, Finding(span, sample.category, "repeat"))
                    )
                    taken.update(range(first, last + 1))
