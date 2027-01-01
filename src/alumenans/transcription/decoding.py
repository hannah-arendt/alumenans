"""From the speech model's table to words.

The table of a recording (`alumenans.document.speech_table`) gives, for
every frame, the log-probability of each piece that may be written there.
A piece is written once for each run of frames that holds it, so one text
can be written in many ways: by holding its pieces for other frames, and by
putting blanks between them. The probability of a text is the sum over all
those ways.

A wording is what a text says, whatever its case and punctuation. This
module reads two things from a table, with one search:

- `words` reads the words of the recording. The table falls into stretches
  between frames that are surely blank, and the text of a stretch is its
  most probable wording.
- `other_wordings` gives what else the model might have written over the
  frames of one word. Proofreading suggests these. Such a wording is
  spelled only when its spelling is asked for, because the spelling takes
  a search of its own and proofreading suggests few of the wordings.

Both are read from the table as the interview stores it, so the text of a
transcript is what a later reading of its table gives.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import cached_property
from typing import Callable, Hashable, Mapping, Sequence

from alumenans.document.speech_table import SpeechTable
from alumenans.text import bare

# A word's other wordings are listed down to this probability, relative to
# the wording that is written.
ALTERNATIVE_FLOOR = 0.01
# The search: how many unfinished entries it carries from frame to frame,
# and how many pieces of a frame it tries, the most probable ones.
BEAM_WIDTH = 24
PIECES_PER_FRAME = 6
# The search for the other wordings of a word carries more entries. Where
# the model doubted several letters of a word, its wordings are many and
# close to each other, and a search of BEAM_WIDTH ends without most of them.
OTHER_WORDINGS_WIDTH = 100
# Two texts are one wording if they differ only in case and in these marks.
# A hyphen and an apostrophe are parts of a word and are not among them.
FOLDED_MARKS = frozenset('.,?!:;…«»"—')
# How many frames the last word of a recording lasts from its last piece.
_LAST_WORD_FRAMES = 3

Frame = Mapping[int, float]


@dataclass(frozen=True)
class TimedWord:
    """A word as the speech model wrote it, with the time at which it is
    heard in the recording, in seconds."""

    start: float
    end: float
    text: str
    # How sure the speech model was of the word, from 0 to 1.
    confidence: float | None = None


@dataclass(frozen=True)
class OtherWording:
    """Another wording that the speech model considered for the frames of
    a word. It may be several words."""

    # What the wording says: without case, and without the marks at the
    # edges of its words.
    text: str
    # Its probability relative to the wording that is written.
    share: float
    # Where the wording was found: the table, the frames, and the wording
    # as the search has it there.
    _table: SpeechTable = field(repr=False)
    _low: int = field(repr=False)
    _high: int = field(repr=False)
    _wording: str = field(repr=False)

    @cached_property
    def spelled(self) -> str | None:
        """How the model would most probably write the wording: with its
        capitals and with the marks inside its words, and without the
        marks at the edges of its words. None if the search for the
        spelling ends without one."""

        table = self._table
        sequence = _spelling(table.frames(self._low, self._high), table.blank, _folds(table), self._wording)
        return None if sequence is None else _without_edges("".join(table.pieces[piece] for piece in sequence))


def words(table: SpeechTable) -> list[TimedWord]:
    """Reads the words of a recording from its table. Returns them in the
    order in which they are said, each with its time and the model's
    confidence in it.

    A word begins at the frame of its first piece and lasts until the next
    word begins, so its time includes the pause after it."""

    folds = _folds(table)
    alike = _alike(table.pieces)
    # Every written piece, the frame in which it begins, and how sure the
    # model was of it.
    pieces: list[int] = []
    begins: list[int] = []
    surest: list[float] = []
    for low, high in table.stretches():
        frames = table.frames(low, high)
        sequence = _text(frames, table.blank, folds)
        for piece, (first, after) in zip(sequence, _placed(frames, sequence, table.blank)):
            pieces.append(piece)
            begins.append(low + first)
            # The piece is taken at the frame where the model was surest
            # of it, so that a sound held long does not count against the
            # word. A capital and a small letter are one piece.
            surest.append(
                max(
                    math.fsum(math.exp(frame[same]) for same in alike[piece] if same in frame)
                    for frame in frames[first:after]
                )
            )

    texts = [table.pieces[piece] for piece in pieces]
    read: list[TimedWord] = []
    for group, stop in _word_groups(texts):
        text = "".join(texts[place] for place in group).strip()
        if not text:
            continue
        first = begins[group[0]]
        after = begins[stop] if stop < len(begins) else min(len(table), begins[group[-1]] + _LAST_WORD_FRAMES)
        # Marks are left out of the confidence: doubt about how to write a
        # word is not doubt about the word.
        lettered = [surest[place] for place in group if any(character.isalnum() for character in texts[place])]
        read.append(
            TimedWord(
                first * table.frame_seconds,
                max(first + 1, after) * table.frame_seconds,
                text,
                round(min(1.0, min(lettered)), 4) if lettered else None,
            )
        )
    return read


def other_wordings(table: SpeechTable, start: float, end: float, written: str) -> tuple[OtherWording, ...]:
    """Returns the other wordings that the model considered for the frames
    from `start` to `end`, which are times in seconds. `written` is the
    text that the transcript has there. The wordings are returned most
    probable first, each with its probability relative to the wording of
    `written`.

    Wordings that differ only in the marks at the edges of their words,
    such as a hyphen after a word that is cut off, are one wording here,
    and their probabilities are added."""

    low = min(len(table), max(0, round(start / table.frame_seconds)))
    high = min(len(table), max(low, round(end / table.frame_seconds)))
    frames = table.frames(low, high)
    folds = _folds(table)
    # The search tells "word" from " word" and from "word-". A group of
    # such wordings is spelled as the most probable of them.
    found: dict[str, tuple[float, str]] = {}
    for wording, value in _wordings(frames, table.blank, folds, OTHER_WORDINGS_WIDTH):
        key = _without_edges(wording)
        before = found.get(key)
        found[key] = (value, wording) if before is None else (_log_sum(before[0], value), before[1])
    own = found.pop(_without_edges(_folded(written)), None)
    found.pop("", None)
    if not found:
        return ()
    base = own[0] if own is not None else max(value for value, _ in found.values())
    listed = []
    for text, (value, wording) in sorted(found.items(), key=lambda entry: -entry[1][0]):
        share = math.exp(value - base)
        if share < ALTERNATIVE_FLOOR:
            break
        listed.append(OtherWording(text, round(share, 4), table, low, high, wording))
    return tuple(listed)


def _text(frames: Sequence[Frame], blank: int, folds: Sequence[str]) -> tuple[int, ...]:
    """Returns the pieces that are written for a stretch: its most probable
    wording, written as the most probable sequence of pieces that says it."""

    wording = _wordings(frames, blank, folds)[0][0]
    sequence = _spelling(frames, blank, folds, wording)
    if sequence is None:
        # The search for the spelling carried no sequence of that wording
        # to the end. The most probable sequence of all is written then.
        sequence = _search(frames, blank, (), lambda prefix, piece: prefix + (piece,))[0][0]
    return sequence


def _wordings(
    frames: Sequence[Frame], blank: int, folds: Sequence[str], width: int = BEAM_WIDTH
) -> list[tuple[str, float]]:
    """Returns the most probable wordings of some frames, each with its
    log-probability, most probable first. The search carries `width`
    entries."""

    return _search(frames, blank, "", lambda wording, piece: _longer(wording, folds[piece]), width)


def _spelling(frames: Sequence[Frame], blank: int, folds: Sequence[str], wording: str) -> tuple[int, ...] | None:
    """Returns the most probable sequence of pieces that says a wording
    over some frames. Returns None if the search does not end with one."""

    def longer(entry: tuple[tuple[int, ...], str], piece: int):
        said = _longer(entry[1], folds[piece])
        return (entry[0] + (piece,), said) if wording.startswith(said) else None

    for (sequence, said), _ in _search(frames, blank, ((), ""), longer):
        if said == wording:
            return sequence
    return None


def _search(
    frames: Sequence[Frame],
    blank: int,
    start: Hashable,
    longer: Callable,
    width: int = BEAM_WIDTH,
) -> list[tuple]:
    """Searches some frames for their most probable entries (CTC prefix
    beam search), carrying `width` entries from frame to frame. Returns
    the entries with their log-probabilities, most probable first.

    An entry is whatever `longer` makes of the pieces that are written:
    `longer(entry, piece)` returns the entry that one more piece gives, or
    None if that is not to be followed. `start` is the entry of no pieces.
    Every way of holding and spacing pieces that gives an entry counts
    toward it, so the probability of an entry is a sum over those ways.

    For an entry, the search keeps the probability of the ways that end in
    a blank and, for every piece, of the ways that end in that piece: the
    same piece again is a new piece only after a blank."""

    never = -math.inf
    beams: dict = {start: (0.0, {})}
    totals: dict = {start: 0.0}
    for frame in frames:
        tried = sorted(frame, key=frame.__getitem__, reverse=True)[:PIECES_PER_FRAME]
        fresh: dict = {}
        for entry, (ends_blank, ends_piece) in beams.items():
            either = ends_blank
            for value in ends_piece.values():
                either = _log_sum(either, value)
            for piece in tried:
                value = frame[piece]
                if piece == blank:
                    slot = fresh.setdefault(entry, [never, {}])
                    slot[0] = _log_sum(slot[0], either + value)
                    continue
                held, others = ends_piece.get(piece), either
                if held is not None:
                    # The piece is still being held.
                    slot = fresh.setdefault(entry, [never, {}])
                    slot[1][piece] = _log_sum(slot[1].get(piece, never), held + value)
                    others = ends_blank
                    for other, other_value in ends_piece.items():
                        if other != piece:
                            others = _log_sum(others, other_value)
                if others > never:
                    extended = longer(entry, piece)
                    if extended is not None:
                        slot = fresh.setdefault(extended, [never, {}])
                        slot[1][piece] = _log_sum(slot[1].get(piece, never), others + value)
        totals = {}
        for entry, (ends_blank, ends_piece) in fresh.items():
            total = ends_blank
            for value in ends_piece.values():
                total = _log_sum(total, value)
            totals[entry] = total
        beams = {entry: tuple(fresh[entry]) for entry in sorted(fresh, key=lambda entry: -totals[entry])[:width]}
    return [(entry, totals[entry]) for entry in beams]


def _placed(frames: Sequence[Frame], sequence: Sequence[int], blank: int) -> list[tuple[int, int]]:
    """Places a sequence of pieces on some frames: returns, for every
    piece, the frame in which it begins and the frame after the last one
    that holds it, on the most probable way of holding and spacing the
    sequence."""

    if not sequence:
        return []
    # A way is a walk through these states: a blank, then every piece with
    # a blank after it.
    states = [blank]
    for piece in sequence:
        states += [piece, blank]
    count, never = len(states), -math.inf
    score = [never] * count
    score[0], score[1] = frames[0].get(states[0], never), frames[0].get(states[1], never)
    came: list[list[int]] = []
    for frame in frames[1:]:
        fresh, back = [never] * count, [0] * count
        for state in range(count):
            best, source = score[state], state
            if state >= 1 and score[state - 1] > best:
                best, source = score[state - 1], state - 1
            # A blank between two pieces may be left out, unless the two
            # are the same piece.
            if state >= 2 and state % 2 == 1 and states[state] != states[state - 2] and score[state - 2] > best:
                best, source = score[state - 2], state - 2
            if best > never:
                fresh[state], back[state] = best + frame.get(states[state], never), source
        came.append(back)
        score = fresh
    state = count - 1 if score[count - 1] >= score[count - 2] else count - 2
    first = [0] * len(sequence)
    after = [0] * len(sequence)
    for row in range(len(frames) - 1, -1, -1):
        if state % 2 == 1:
            first[state // 2] = row
            after[state // 2] = max(after[state // 2], row + 1)
        if row:
            state = came[row - 1][state]
    return list(zip(first, after))


def _word_groups(pieces: Sequence[str]) -> list[tuple[list[int], int]]:
    """Returns the places of the pieces of each word, and the place where
    the word stops: the piece that begins the next word, or a piece that
    is only a space."""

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


def _folded(text: str) -> str:
    """Returns a text without its case and without the marks that a
    wording does not tell apart."""

    return "".join(character for character in text.casefold() if character not in FOLDED_MARKS)


def _without_edges(text: str) -> str:
    """Returns a text without the marks at the edges of its words, and
    with one space between two words."""

    return " ".join(filter(None, map(bare, text.split())))


def _folds(table: SpeechTable) -> list[str]:
    """Returns, for every piece of a table, what the piece adds to a
    wording. The blank adds nothing."""

    return ["" if piece == table.blank else _folded(text) for piece, text in enumerate(table.pieces)]


def _longer(wording: str, added: str) -> str:
    """Returns a wording with what one more piece adds to it. Two spaces
    in a row are one."""

    if wording.endswith(" ") and added.startswith(" "):
        added = added[1:]
    return wording + added


def _alike(pieces: Sequence[str]) -> list[list[int]]:
    """Returns, for each piece, the pieces that differ from it only in
    case, the piece itself among them."""

    groups: dict[str, list[int]] = {}
    for piece, text in enumerate(pieces):
        groups.setdefault(text.casefold(), []).append(piece)
    return [groups[text.casefold()] for text in pieces]


def _log_sum(first: float, second: float) -> float:
    """Returns the logarithm of the sum of two probabilities that are
    given by their logarithms."""

    if first < second:
        first, second = second, first
    return first if second == -math.inf else first + math.log1p(math.exp(second - first))
