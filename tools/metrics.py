"""The measures of the corpus: how far what the program made is from what a
person made of the same recording.

    recognition    the share of misrecognised words (WER), and the words
                   and the changes of speaker that went to the wrong voice;
    flags          whether the proofreading flags are on the words the
                   reference corrects, and how the speech model's
                   confidence goes with being wrong;
    personal data  how many of the marks the search found, and how many of
                   its findings are on a mark;
    grouping       whether the places the program put together name one
                   thing.

Each is a function of plain values and reads no file: `tools/corpus.py`
knows the cases, runs the stages and asks here what their output is worth.
Every measure is defined here and nowhere else. After that, a change either
improves a number or it doesn't.
"""

from __future__ import annotations

import bisect
import itertools
import re
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import permutations
from pathlib import Path
from typing import Hashable, Iterable, Mapping, Sequence

import numpy as np

# The tools stand outside the package; in a checkout it is taken from src/.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from alumenans.languages import Language  # noqa: E402
from alumenans.lexicon import filler  # noqa: E402
from alumenans.text import normalized  # noqa: E402


TIMECODE = r"^\s*\[?\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{2}(?:[.,]\d+)?)\s*\]?\s*"
# The last line of a reference: where the recording ends.
CLOSING_LINE = re.compile(TIMECODE + "$")


@lru_cache(maxsize=None)
def _speaker_line(language: Language, timecoded: bool) -> re.Pattern:
    """A line that begins a turn: "Speaker 2: text", after a timecode or
    without one. The speaker is called what the language calls it, so that
    a line of the text that happens to begin with a word and a number is
    not taken for a turn."""

    speaker = re.escape(language.default_pseudonyms["speaker"])
    return re.compile(
        (TIMECODE if timecoded else r"^\s*") + rf"(?i:{speaker})\s*(\d{{1,2}})\s*[:.]\s*(.*)$"
    )


# What is counted: a word or a number, of letters and digits of any script.
WORD = re.compile(r"[^\W_]+(?:[-'’][^\W_]+)*")
# A change of speaker in a transcript answers a change in the reference if it
# is at most this many words away.
CHANGE_REACH = 2
# The lower edges of the bands of the speech model's confidence.
CONFIDENCE_BANDS = (0.0, 0.42, 0.62, 0.72, 0.85, 0.95)


@dataclass(frozen=True)
class ReferenceTurn:
    start: float
    speaker: int
    text: str


@dataclass(frozen=True)
class Reference:
    """The whole annotated stretch: the turns and the point where annotation ends.

    The closing timecode is mandatory. Without it the last turn has no end,
    and then WER is computed over one stretch and attribution errors over
    another, shorter one. The difference is noticeable, and the cause is
    not obvious."""

    turns: tuple[ReferenceTurn, ...]
    end: float

    def __iter__(self):
        return iter(self.turns)

    def __len__(self) -> int:
        return len(self.turns)

    def __getitem__(self, index):
        return self.turns[index]


@dataclass
class ErrorCounts:
    substitutions: int = 0
    deletions: int = 0
    insertions: int = 0
    reference_words: int = 0

    @property
    def errors(self) -> int:
        return self.substitutions + self.deletions + self.insertions

    @property
    def rate(self) -> float:
        return self.errors / self.reference_words if self.reference_words else 0.0

    def as_dict(self) -> dict:
        return {
            "wer": round(self.rate, 4),
            "errors": self.errors,
            "substitutions": self.substitutions,
            "deletions": self.deletions,
            "insertions": self.insertions,
            "reference_words": self.reference_words,
        }


@dataclass
class SpeakerScore:
    """How the speakers of a transcript stand to those of the reference,
    counted in words (see `speaker_errors`)."""

    # The pairs of aligned words, and those of them whose speakers differ.
    words: int = 0
    wrong_words: int = 0
    # The changes of speaker in the reference: how many the transcript has
    # at the same word, how many it has one or two words off, and how many
    # it lacks.
    changes: int = 0
    at_the_same_word: int = 0
    off: int = 0
    missing: int = 0
    # The changes of speaker in the transcript that answer no change of the
    # reference.
    false: int = 0
    # The speaker of the reference for each speaker of the transcript.
    mapping: dict[int, int] = field(default_factory=dict)

    @property
    def repairs(self) -> int:
        """What a person has to repair: every change of the reference that
        the transcript does not have at the same word, and every false
        change."""

        return self.off + self.missing + self.false

    def as_dict(self) -> dict:
        return {
            "repairs": self.repairs,
            "wrong_words": self.wrong_words,
            "words": self.words,
            "changes": self.changes,
            "at_the_same_word": self.at_the_same_word,
            "off": self.off,
            "missing": self.missing,
            "false": self.false,
            "mapping": {str(key): value for key, value in sorted(self.mapping.items())},
        }


# ---------------------------------------------------------------------------
# Reference
# ---------------------------------------------------------------------------


def parse_timecode(hours: str | None, minutes: str, seconds: str) -> float:
    return (
        (int(hours) if hours else 0) * 3600
        + int(minutes) * 60
        + float(str(seconds).replace(",", "."))
    )


def parse_reference(text: str, language: Language) -> Reference:
    """Reads a reference of the form ``[01:23] Speaker 2: text``.

    Lines without a timecode are appended to the previous turn: that makes
    annotating by hand easier, without fear of a stray line break. The last
    line is a lone timecode: it says where the annotated stretch ends."""

    turns: list[ReferenceTurn] = []
    closing: float | None = None
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = _speaker_line(language, True).match(line)
        if match:
            if closing is not None:
                raise ValueError(
                    "The reference has more turns after the closing timecode."
                )
            turns.append(
                ReferenceTurn(
                    start=parse_timecode(match.group(1), match.group(2), match.group(3)),
                    speaker=int(match.group(4)),
                    text=match.group(5).strip(),
                )
            )
            continue
        ending = CLOSING_LINE.match(line)
        if ending and turns:
            closing = parse_timecode(ending.group(1), ending.group(2), ending.group(3))
            continue
        plain = _speaker_line(language, False).match(line)
        if plain:
            raise ValueError(
                "The reference has a turn without a timecode: "
                f"«{line[:60]}». Expected format: [01:23] Speaker 2: text."
            )
        if turns:
            turns[-1] = ReferenceTurn(
                turns[-1].start,
                turns[-1].speaker,
                f"{turns[-1].text} {line}".strip(),
            )
    if not turns:
        raise ValueError("No timecoded turn found in the reference.")
    if closing is None:
        raise ValueError(
            "The reference needs a closing timecode on a line of its own at the end, "
            "e.g. «[10:00]». Without it the last turn has no end."
        )
    if closing <= turns[-1].start:
        raise ValueError(
            "The closing timecode must come after the start of the last turn."
        )
    return Reference(tuple(turns), closing)


# ---------------------------------------------------------------------------
# Recognition
# ---------------------------------------------------------------------------


def normalize_words(text: str, language: Language) -> list[str]:
    """Words in comparable form: normalized, without punctuation, fillers
    in one spelling."""

    words = []
    for match in WORD.finditer(str(text or "")):
        word = normalized(match.group(0), language).replace("’", "'")
        sound = filler(word, language)
        if sound is None:
            words.append(word)
        else:
            words.append(sound)
    return words


def alignment(
    reference: Sequence[str],
    hypothesis: Sequence[str],
) -> list[tuple[str, int | None, int | None]]:
    """The shortest way from the reference's words to the hypothesis's
    (Levenshtein), as operations in order, each with the place of its word
    in the reference and in the hypothesis: ("=", r, h) the same word,
    ("S", r, h) another word in its place, ("D", r, None) a word left out,
    ("I", None, h) a word added.

    Of the ways that are equally short, one with the fewest substitutions:
    a word that both have is then not counted as replaced."""

    codes: dict[str, int] = {}
    ref = np.asarray([codes.setdefault(word, len(codes)) for word in reference], dtype=np.int64)
    hyp = np.asarray([codes.setdefault(word, len(codes)) for word in hypothesis], dtype=np.int64)
    rows, columns = len(ref), len(hyp)
    # One number orders the ways by length and then by substitutions: every
    # operation costs `step`, and a substitution one more.
    step = min(rows, columns) + 1
    added = np.arange(columns + 1, dtype=np.int64) * step
    # For each cell, the operation that led to it: 0 for a word kept or
    # substituted, 1 for a word left out, 2 for a word added.
    came = np.empty((rows + 1, columns + 1), dtype=np.uint8)
    came[0] = 2
    previous = added
    for row in range(1, rows + 1):
        kept = previous[:-1] + (hyp != ref[row - 1]) * (step + 1)
        left_out = previous[1:] + step
        current = np.empty(columns + 1, dtype=np.int64)
        current[0] = row * step
        current[1:] = np.minimum(kept, left_out)
        # A word added costs one step more than the cell to the left: the
        # running minimum does that for the whole row at once.
        current = np.minimum.accumulate(current - added) + added
        came[row, 0] = 1
        came[row, 1:] = np.where(
            current[1:] == kept, 0, np.where(current[1:] == left_out, 1, 2)
        )
        previous = current

    operations: list[tuple[str, int | None, int | None]] = []
    row, column = rows, columns
    while row or column:
        move = came[row, column]
        if move == 0:
            row, column = row - 1, column - 1
            operations.append(("=" if ref[row] == hyp[column] else "S", row, column))
        elif move == 1:
            row -= 1
            operations.append(("D", row, None))
        else:
            column -= 1
            operations.append(("I", None, column))
    operations.reverse()
    return operations


def align_words(
    reference: Sequence[str],
    hypothesis: Sequence[str],
) -> ErrorCounts:
    """Word-level Levenshtein distance, counting each kind of error separately."""

    kinds = [kind for kind, _, _ in alignment(reference, hypothesis)]
    return ErrorCounts(kinds.count("S"), kinds.count("D"), kinds.count("I"), len(reference))


def word_error_rate(
    reference: Reference | Iterable[ReferenceTurn] | str,
    hypothesis: Iterable[dict] | str,
    language: Language,
) -> ErrorCounts:
    """WER over the whole annotated part, without relying on turn boundaries."""

    if isinstance(reference, str):
        reference_text = reference
    else:
        reference_text = " ".join(turn.text for turn in reference)
    if isinstance(hypothesis, str):
        hypothesis_text = hypothesis
    else:
        hypothesis_text = " ".join(
            str(turn.get("text") or "") for turn in hypothesis
        )
    return align_words(
        normalize_words(reference_text, language),
        normalize_words(hypothesis_text, language),
    )


# ---------------------------------------------------------------------------
# Proofreading flags
# ---------------------------------------------------------------------------


def wrong_words(reference: str, words: Sequence[str], language: Language) -> list[bool | None]:
    """For each word of a transcript, whether it is wrong: the reference
    has another word in its place, or none. None for a word with nothing
    to compare, such as a lone dash.

    A word the transcript lacks is not counted here: there is nothing to
    put a flag on."""

    tokens: list[str] = []
    owner: list[int] = []
    for index, word in enumerate(words):
        for token in normalize_words(word, language):
            tokens.append(token)
            owner.append(index)
    wrong: list[bool | None] = [None] * len(words)
    for kind, _, place in alignment(normalize_words(reference, language), tokens):
        if place is not None:
            wrong[owner[place]] = bool(wrong[owner[place]]) or kind != "="
    return wrong


def flag_quality(
    wrong: Sequence[bool | None],
    flags: Iterable[Iterable[int]],
) -> dict:
    """How well the flags point at the wrong words. Each flag is given as
    the places of the words it is on."""

    flags = [tuple(flag) for flag in flags]
    flagged = {place for flag in flags for place in flag}
    return {
        "words": sum(1 for value in wrong if value is not None),
        "wrong_words": sum(1 for value in wrong if value),
        "flags": len(flags),
        "flags_on_wrong_words": sum(
            1 for flag in flags if any(wrong[place] for place in flag)
        ),
        "wrong_words_with_a_flag": sum(1 for place in flagged if wrong[place]),
    }


def confidence_bands(
    confidences: Sequence[float | None],
    wrong: Sequence[bool | None],
    edges: Sequence[float] = CONFIDENCE_BANDS,
) -> list[dict]:
    """How many words the speech model wrote with a confidence in each
    band, and how many of them are wrong. A band runs from its edge up to
    the next one."""

    bands = [{"from": edge, "words": 0, "wrong": 0} for edge in edges]
    for confidence, value in zip(confidences, wrong):
        if confidence is None or value is None:
            continue
        band = bands[max(0, bisect.bisect_right(edges, confidence) - 1)]
        band["words"] += 1
        band["wrong"] += int(value)
    return bands


# ---------------------------------------------------------------------------
# Speakers
# ---------------------------------------------------------------------------


def best_mapping(
    weights: dict[tuple[int, int], float],
    found: Sequence[int],
    expected: Sequence[int],
) -> dict[int, int]:
    """Matches up voice numbers: the program numbers them its own way.

    ``weights`` is the weight of a (program voice, reference speaker) pair,
    such as the number of words that the two share. The matching with the
    largest total weight is sought."""

    found = sorted(set(found))
    expected = sorted(set(expected))
    if not found or not expected:
        return {}

    if len(found) <= 7 and len(expected) <= 7:
        best_score, best_arrangement = -1.0, {}
        if len(found) <= len(expected):
            candidates = (
                dict(zip(found, arrangement))
                for arrangement in permutations(expected, len(found))
            )
        else:
            candidates = (
                dict(zip(arrangement, expected))
                for arrangement in permutations(found, len(expected))
            )
        for mapping in candidates:
            score = sum(weights.get(pair, 0.0) for pair in mapping.items())
            if score > best_score:
                best_score, best_arrangement = score, mapping
        return best_arrangement

    mapping: dict[int, int] = {}
    taken: set[int] = set()
    for (candidate, target), _ in sorted(
        weights.items(), key=lambda item: item[1], reverse=True
    ):
        if candidate in mapping or target in taken:
            continue
        mapping[candidate] = target
        taken.add(target)
    return mapping


def speaker_errors(
    reference: Reference | Iterable[ReferenceTurn],
    hypothesis: Iterable[dict],
    language: Language,
) -> SpeakerScore:
    """Compares the speakers of a transcript with those of the reference,
    word by word.

    The words of the two are aligned as for the word error rate, and only
    the pairs of aligned words are judged. A word that only one side has
    counts neither for nor against: a reference may leave out sounds of
    encouragement on purpose, so a turn of the transcript that is made of
    such words is not an error.

    A change of speaker is a place in the sequence of pairs where the
    speaker differs from the speaker of the pair before. A change of the
    reference is answered by at most one change of the transcript, to the
    same speaker and at most CHANGE_REACH words away. Without an answer it
    is missing, and a change of the transcript that answers none is false."""

    expected_words: list[str] = []
    expected_speakers: list[int] = []
    for turn in reference:
        words = normalize_words(turn.text, language)
        expected_words += words
        expected_speakers += [turn.speaker] * len(words)
    found_words: list[str] = []
    found_speakers: list[int] = []
    for turn in hypothesis:
        words = normalize_words(str(turn.get("text") or ""), language)
        found_words += words
        found_speakers += [int(turn["speaker"])] * len(words)

    pairs = [
        (found_speakers[found], expected_speakers[expected])
        for _, expected, found in alignment(expected_words, found_words)
        if expected is not None and found is not None
    ]
    weights: dict[tuple[int, int], float] = {}
    for pair in pairs:
        weights[pair] = weights.get(pair, 0.0) + 1
    mapping = best_mapping(weights, [found for found, _ in pairs], [expected for _, expected in pairs])
    said = [mapping.get(found) for found, _ in pairs]
    expected = [speaker for _, speaker in pairs]

    def changes(speakers: Sequence[int | None]) -> list[int]:
        return [place for place in range(1, len(speakers)) if speakers[place] != speakers[place - 1]]

    expected_changes, said_changes = changes(expected), changes(said)
    # The nearest pairs of changes are matched first.
    candidates = sorted(
        (abs(there - here), one, other)
        for one, there in enumerate(expected_changes)
        for other, here in enumerate(said_changes)
        if abs(there - here) <= CHANGE_REACH and expected[there] == said[here]
    )
    distances: dict[int, int] = {}
    answering: set[int] = set()
    for distance, one, other in candidates:
        if one not in distances and other not in answering:
            distances[one] = distance
            answering.add(other)
    at_the_same_word = sum(1 for distance in distances.values() if distance == 0)
    return SpeakerScore(
        words=len(pairs),
        wrong_words=sum(1 for one, other in zip(expected, said) if one != other),
        changes=len(expected_changes),
        at_the_same_word=at_the_same_word,
        off=len(distances) - at_the_same_word,
        missing=len(expected_changes) - len(distances),
        false=len(said_changes) - len(answering),
        mapping=mapping,
    )


# ---------------------------------------------------------------------------
# Flags, as shares
# ---------------------------------------------------------------------------


def flag_scores(counts: Mapping[str, int]) -> dict:
    """Of the counts of `flag_quality`: the share of the flags that are on
    a wrong word, and the share of the wrong words that have a flag. A
    share of nothing is left out."""

    scores = {}
    if counts["flags"]:
        scores["precision"] = round(counts["flags_on_wrong_words"] / counts["flags"], 4)
    if counts["wrong_words"]:
        scores["recall"] = round(counts["wrong_words_with_a_flag"] / counts["wrong_words"], 4)
    return scores


# ---------------------------------------------------------------------------
# Personal data
#
# A place is where a finding or a mark stands: its turn ("turn"), the
# characters of the turn it covers ("start", "stop") and its category
# ("cat"). A finding is on a mark when the two overlap: demanding edges
# that match to the character makes no sense, since a surname and the full
# name do the job equally well.
# ---------------------------------------------------------------------------


def base(category: str) -> str:
    """The category without its kind: "place:city" is a "place"."""

    return category.split(":")[0]


def overlap(first: Mapping, second: Mapping) -> bool:
    return first["turn"] == second["turn"] and first["start"] < second["stop"] and first["stop"] > second["start"]


def met(places: Sequence[Mapping], others: Sequence[Mapping]) -> list[bool]:
    """For each of the places, whether one of the others overlaps it."""

    return [any(overlap(place, other) for other in others) for place in places]


def detection_scores(found: Sequence[Mapping], marks: Sequence[Mapping]) -> dict:
    """How the findings of the search meet the marks of the reference.

    A finding is a hit when it overlaps a mark, and a false alarm otherwise;
    a mark is found when a finding overlaps it. Precision is the share of
    the findings that are hits, recall the share of the marks that are
    found. Of the marks that are found, category accuracy is the share
    with a finding of their own category on them."""

    hits = sum(met(found, marks))
    on_marks = [[finding for finding in found if overlap(finding, mark)] for mark in marks]
    marks_found = sum(1 for on in on_marks if on)
    right = sum(
        1 for mark, on in zip(marks, on_marks) if any(base(finding["cat"]) == base(mark["cat"]) for finding in on)
    )
    return {
        "findings": len(found),
        "hits": hits,
        "false_alarms": len(found) - hits,
        "marks": len(marks),
        "marks_found": marks_found,
        "precision": round(hits / len(found), 4) if found else 0.0,
        "recall": round(marks_found / len(marks), 4) if marks else 0.0,
        "category_accuracy": round(right / marks_found, 4) if marks_found else 0.0,
    }


# ---------------------------------------------------------------------------
# Grouping
# ---------------------------------------------------------------------------


def grouping_scores(made: Mapping[Hashable, Hashable], reference: Mapping[Hashable, Hashable]) -> dict:
    """How the program's groups meet the reference's, counted in pairs of
    places. Each argument says of a place which group it is in. Precision
    is the share of the pairs the program put together that the reference
    has together, recall the share of the pairs the reference has together
    that the program put together. Only the places both know count; a
    share of nothing is left out."""

    pairs = list(itertools.combinations(sorted(made.keys() & reference.keys()), 2))
    together = {pair for pair in pairs if made[pair[0]] == made[pair[1]]}
    one_thing = {pair for pair in pairs if reference[pair[0]] == reference[pair[1]]}
    scores = {}
    if together:
        scores["precision"] = round(len(together & one_thing) / len(together), 4)
    if one_thing:
        scores["recall"] = round(len(together & one_thing) / len(one_thing), 4)
    return scores


# ---------------------------------------------------------------------------
# Recognition, as one report
# ---------------------------------------------------------------------------


def evaluate(
    reference: Reference,
    result: dict,
    language: Language,
) -> dict:
    """Computes the metrics over the part of the recording annotated by hand.

    The recognition and the speakers are measured over one and the same
    window, from zero to the closing timecode. A program turn falls into the window if it began
    in it: that way a short tail past the boundary doesn't turn into a
    bunch of deletions."""

    window_end = reference.end
    turns = [turn for turn in (result.get("turns") or []) if isinstance(turn, dict)]
    inside = [
        turn for turn in turns if float(turn.get("start") or 0.0) < window_end
    ]
    recognition = word_error_rate(reference, inside, language)
    speakers = speaker_errors(reference, inside, language)
    return {
        "window_seconds": round(window_end, 2),
        "reference_turns": len(reference),
        "hypothesis_turns": len(inside),
        "recognition": recognition.as_dict(),
        "speakers": speakers.as_dict(),
    }
