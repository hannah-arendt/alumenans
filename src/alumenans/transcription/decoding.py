"""From the speech model's table to words.

For a chunk of audio the speech model gives a table: for every frame (40 ms
for GigaAM; the model says how long)
the log-probability of each piece of its vocabulary, a piece being a letter,
a few letters or a mark, and one of them the blank that stands for "nothing
new here". The text is read off the table by taking the most probable piece
of each frame and writing a piece once for each run of frames that holds it.

The table says more than the text, and it is gone once transcription ends.
So two things are taken from it here and kept with each word: how sure the
model was of the word, and what else it might have written in its place.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np

from alumenans.text import bare

# A word's other wordings are kept down to this probability, relative to
# the wording written. Proofreading offers one only well above this, so
# its own threshold can change without transcribing again.
ALTERNATIVE_FLOOR = 0.01
# The search for other wordings: how many unfinished wordings it carries
# from frame to frame, and which pieces of a frame it tries.
BEAM_WIDTH = 24
PIECES_PER_FRAME = 6
PIECE_FLOOR = -9.0


@dataclass(frozen=True)
class TimedWord:
    """A word as the speech model wrote it, with the time at which it is
    heard in the recording, in seconds."""

    start: float
    end: float
    text: str
    # How sure the speech model was of the word, from 0 to 1.
    confidence: float | None = None
    # The model's other wordings for the word's stretch of audio, most
    # probable first, each with its probability relative to this wording.
    alternatives: tuple[tuple[str, float], ...] = ()


def recognized_words(
    table: np.ndarray,
    vocabulary: Mapping[int, str],
    blank: int,
    *,
    frame_seconds: float,
    chunk_start: float,
    chunk_end: float,
) -> list[TimedWord]:
    """The words of a chunk, each with its time in the recording, the
    model's confidence in it and its other wordings.

    `vocabulary` gives each piece's text; a piece that begins a word begins
    with a space."""

    best = table.argmax(axis=1)
    held = best != blank
    held[1:] &= best[1:] != best[:-1]
    # Where each written piece begins, and the frames that hold it.
    frames = np.flatnonzero(held)
    pieces = [vocabulary[int(best[frame])] for frame in frames]
    alike = _alike(vocabulary)

    def time(frame: int) -> float:
        return min(chunk_end, chunk_start + frame * frame_seconds)

    words: list[TimedWord] = []
    for group, stop in _word_groups(pieces):
        text = "".join(pieces[place] for place in group).strip()
        if not text:
            continue
        first = int(frames[group[0]])
        # The word lasts until the next one begins; the last word of the
        # chunk, a little past its last piece.
        if stop < len(frames):
            after = int(frames[stop])
            end = time(after)
        else:
            after = len(table)
            end = min(chunk_end, time(int(frames[group[-1]])) + 0.12)
        start = time(first)
        words.append(
            TimedWord(
                start,
                max(start + frame_seconds, end),
                text,
                _confidence(table, best, frames, pieces, group, alike),
                _alternatives(table[first:after], vocabulary, blank, text),
            )
        )
    return words


def _word_groups(pieces: Sequence[str]) -> list[tuple[list[int], int]]:
    """The places of the pieces of each word, and the place where the word
    stops: the piece that begins the next word, or a piece that is only a
    space."""

    groups: list[tuple[list[int], int]] = []
    current: list[int] = []
    for place, piece in enumerate(pieces):
        if piece[:1].isspace() and current:
            groups.append((current, place))
            current = []
        if piece.strip():
            current.append(place)
        elif current:
            groups.append((current, place))
            current = []
    if current:
        groups.append((current, len(pieces)))
    return groups


def _alike(vocabulary: Mapping[int, str]) -> dict[int, np.ndarray]:
    """For each piece, the pieces that differ from it only in case."""

    groups: dict[str, list[int]] = {}
    for piece, text in vocabulary.items():
        groups.setdefault(text.casefold(), []).append(piece)
    return {piece: np.asarray(group) for group in groups.values() for piece in group}


def _confidence(
    table: np.ndarray,
    best: np.ndarray,
    frames: np.ndarray,
    pieces: Sequence[str],
    group: Sequence[int],
    alike: Mapping[int, np.ndarray],
) -> float | None:
    """How sure the model was of a word, from 0 to 1: the probability of
    its least certain piece. A piece is taken at the frame where the model
    was surest of it, so that a sound held long does not count against the
    word. Capital and small letter are one piece, and marks are left out:
    doubt about how to write a word is not doubt about the word. None for
    a word without letters."""

    lowest = None
    for place in group:
        if not any(character.isalnum() for character in pieces[place]):
            continue
        piece = int(best[frames[place]])
        stop = int(frames[place])
        while stop < len(best) and best[stop] == piece:
            stop += 1
        rows = table[int(frames[place]) : stop][:, alike[piece]]
        surest = float(np.logaddexp.reduce(rows, axis=1).max())
        lowest = surest if lowest is None else min(lowest, surest)
    return None if lowest is None else round(math.exp(min(0.0, lowest)), 4)


def _log_sum(first: float, second: float) -> float:
    """The logarithm of the sum of two probabilities given by their
    logarithms."""

    if first < second:
        first, second = second, first
    return first if second == -math.inf else first + math.log1p(math.exp(second - first))


def wording(text: str) -> tuple[str, ...]:
    """What a stretch of text says, whatever its case and punctuation: its
    words in lower case, without the marks at their edges."""

    return tuple(
        word for word in (bare(part).casefold() for part in text.split()) if word
    )


def _alternatives(
    rows: np.ndarray,
    vocabulary: Mapping[int, str],
    blank: int,
    written: str,
) -> tuple[tuple[str, float], ...]:
    """The other wordings the model considered for the frames of a word,
    most probable first, each with its probability relative to the wording
    written. Wordings that differ only in case or punctuation are one,
    given in its most probable spelling, without the marks at the edges of
    its words. A wording may be several words."""

    readings: dict[tuple[str, ...], float] = {}
    spelled: dict[tuple[str, ...], str] = {}
    # The search gives the most probable spellings first.
    for prefix, value in _prefix_search(rows, blank):
        text = "".join(vocabulary[piece] for piece in prefix)
        key = wording(text)
        readings[key] = _log_sum(readings.get(key, -math.inf), value)
        spelled.setdefault(key, " ".join(filter(None, map(bare, text.split()))))
    own = readings.pop(wording(written), None)
    readings.pop((), None)
    if own is None:
        own = max(readings.values(), default=0.0)
    ranked = sorted(
        ((math.exp(value - own), spelled[key]) for key, value in readings.items()),
        reverse=True,
    )
    return tuple(
        (text, round(share, 4)) for share, text in ranked if share >= ALTERNATIVE_FLOOR
    )


def _prefix_search(rows: np.ndarray, blank: int) -> list[tuple[tuple[int, ...], float]]:
    """The most probable sequences of pieces for a stretch of the table,
    each with its log-probability: summed over every way of holding and
    spacing the pieces that gives that sequence (CTC prefix beam search)."""

    # For each sequence so far: the probability of the ways that end in a
    # blank, and of those that end in its last piece.
    beams: dict[tuple[int, ...], tuple[float, float]] = {(): (0.0, -math.inf)}
    for row in rows:
        tried = [
            int(piece)
            for piece in np.argpartition(row, -PIECES_PER_FRAME)[-PIECES_PER_FRAME:]
            if row[piece] > PIECE_FLOOR
        ] or [int(row.argmax())]
        fresh: dict[tuple[int, ...], list[float]] = {}
        for prefix, (ends_blank, ends_piece) in beams.items():
            either = _log_sum(ends_blank, ends_piece)
            for piece in tried:
                value = float(row[piece])
                if piece == blank:
                    slot = fresh.setdefault(prefix, [-math.inf, -math.inf])
                    slot[0] = _log_sum(slot[0], either + value)
                    continue
                longer = fresh.setdefault(prefix + (piece,), [-math.inf, -math.inf])
                if prefix and prefix[-1] == piece:
                    # The same piece again is a new piece only after a
                    # blank; otherwise the piece is still being held.
                    longer[1] = _log_sum(longer[1], ends_blank + value)
                    same = fresh.setdefault(prefix, [-math.inf, -math.inf])
                    same[1] = _log_sum(same[1], ends_piece + value)
                else:
                    longer[1] = _log_sum(longer[1], either + value)
        ranked = sorted(fresh.items(), key=lambda item: -_log_sum(*item[1]))
        beams = {prefix: (values[0], values[1]) for prefix, values in ranked[:BEAM_WIDTH]}
    return [(prefix, _log_sum(*values)) for prefix, values in beams.items()]
