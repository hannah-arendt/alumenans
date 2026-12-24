"""Changing a transcript: retyping a turn's text, splitting and merging
turns, and changing a turn's speaker.

Every edit is a function that takes a transcript and returns a new one. The
old transcript stays as it was. With the new transcript comes a `Replaced`
dictionary that says which words the edit replaced, and by which, so that
anything attached to them (an annotation) can follow the edit. An edit that changes nothing returns
the same transcript. An edit that does not fit the transcript raises
`EditError`.

The rules for words, when a run of n old words becomes m new ones:

* n = m: the words keep their identity and their time. A word whose letters
  changed loses the speech model's confidence and its alternatives; a
  change of case or punctuation alone does not.
* n ≠ m, both at least 1: the new words are new. They share the time from
  the start of the first old word to the end of the last, in proportion to
  their letter count.
* m = 0: the words are removed and their time becomes a gap.
* n = 0: the new words take the silence between their neighbours if there is
  enough of it; otherwise one neighbour shares its time with them.

So an edit never moves the time of a word outside the run it replaced, with
the one exception of that neighbour.
"""

from __future__ import annotations

import math
from dataclasses import replace
from difflib import SequenceMatcher
from typing import Sequence

from alumenans.document.transcript import (
    Author,
    Span,
    Transcript,
    Turn,
    TurnId,
    Word,
    WordId,
    divide_time,
    in_start_order,
    span_words,
)
from alumenans.text import letters

# Silence between two words that is long enough to hold a word typed in
# between them, in seconds.
MINIMUM_SILENCE = 0.15


class EditError(ValueError):
    """The edit does not fit the transcript it was applied to. The message
    is for whoever reads the log. `reason` is the key of what to tell the
    person, in the interface catalog: most edits that do not fit are ones
    the window should not have asked for, and need no more than the general
    one."""

    def __init__(self, message: str, reason: str = "edit.does_not_fit") -> None:
        super().__init__(message)
        self.reason = reason


# What an edit did to the words that were there before it: each word that
# no longer exists, with the words that took its place (none if it was
# deleted). A word that is not in it still exists, though its letters may
# have changed.
Replaced = dict[WordId, tuple[WordId, ...]]


def follow_span(old: Transcript, new: Transcript, replaced: Replaced, span: Span) -> list[Span]:
    """Where a span of the transcript before an edit is after it.

    Replaced words are followed to the words that took their place. The
    result is one span for each turn the words now lie in, in order: two if
    a turn was split inside the span. Empty if every word of the span was
    deleted. Raises `LookupError` if `span` is not a span of `old`."""

    # For each turn, the indexes of the first and the last word found there.
    ends: dict[int, tuple[int, int]] = {}
    for word in span_words(old, span):
        for word_id in replaced.get(word.id, (word.id,)):
            turn, at = new.positions[word_id]
            first, last = ends.get(turn, (at, at))
            ends[turn] = (min(first, at), max(last, at))
    return [
        (new.turns[turn].words[first].id, new.turns[turn].words[last].id)
        for turn, (first, last) in sorted(ends.items())
    ]


# ---------------------------------------------------------------------------
# The edits
# ---------------------------------------------------------------------------


def retext(transcript: Transcript, turn_id: TurnId, text: str) -> tuple[Transcript, Replaced]:
    """Makes a turn read `text`, keeping as many words as it can.

    This is what free editing comes down to: the person changed the turn's
    text in any way they liked, and the words are brought in line with it.
    Words that are still there keep their identity and time; the rest
    follow the rules at the top of this module. Empty text removes the
    turn. Text equal to the turn's own changes nothing."""

    index, turn = _find(transcript, turn_id)
    change = _Rewrite(turn.words, transcript.next_word_id)
    runs = align([word.text for word in turn.words], text.split())
    # From the right, so that the indexes of the runs still to do stay valid.
    for first, count, texts in reversed(runs):
        change.replace(first, count, texts)
    if change.unchanged:
        return transcript, {}
    return (
        _spliced(transcript, index, 1, change.turns_like(turn), next_word_id=change.next_word_id),
        change.replaced,
    )


def split_turn(transcript: Transcript, turn_id: TurnId, at: int) -> tuple[Transcript, Replaced]:
    """Cuts a turn in two before the word at index `at`. The first part
    keeps the turn's identifier, and the second part gets a new one."""

    index, turn = _find(transcript, turn_id)
    if not 0 < at < len(turn.words):
        raise EditError(f"turn {turn.id} cannot be split at word {at}")
    parts = [
        replace(turn, words=turn.words[:at]),
        Turn(transcript.next_turn_id, turn.speaker, turn.words[at:]),
    ]
    return _spliced(transcript, index, 1, parts, next_turn_id=transcript.next_turn_id + 1), {}


def merge_turns(transcript: Transcript, turn_id: TurnId) -> tuple[Transcript, Replaced]:
    """Joins a turn with the turn after it. Both must be by the same
    speaker, and the second must not start before the last word of the
    first. The result keeps the first turn's identifier."""

    index, turn = _find(transcript, turn_id)
    if index + 1 >= len(transcript.turns):
        raise EditError(f"turn {turn.id} is the last one")
    following = transcript.turns[index + 1]
    if following.speaker != turn.speaker:
        raise EditError(
            f"turns {turn.id} and {following.id} have different speakers", reason="edit.different_speakers"
        )
    if following.words[0].start < turn.words[-1].start:
        # The next turn began while this one was still going: its words
        # cannot simply be put after this one's.
        raise EditError(f"turns {turn.id} and {following.id} overlap", reason="edit.turns_overlap")
    merged = replace(turn, words=turn.words + following.words)
    return _spliced(transcript, index, 2, [merged]), {}


def set_speaker(transcript: Transcript, turn_id: TurnId, speaker: int) -> tuple[Transcript, Replaced]:
    """Assigns a whole turn to `speaker`."""

    index, turn = _find(transcript, turn_id)
    if speaker == turn.speaker:
        return transcript, {}
    return _spliced(transcript, index, 1, [replace(turn, speaker=speaker)]), {}


def _find(transcript: Transcript, turn_id: TurnId) -> tuple[int, Turn]:
    """Returns the index of a turn and the turn itself. Raises `EditError`
    if the transcript has no turn with this identifier."""

    index = transcript.turn_indexes.get(turn_id)
    if index is None:
        raise EditError(f"no turn {turn_id}")
    return index, transcript.turns[index]


def _spliced(
    transcript: Transcript, index: int, count: int, turns: Sequence[Turn], **counters: int
) -> Transcript:
    """Returns the transcript with `count` turns, starting at `index`,
    replaced by `turns`. `counters` gives the new value of `next_word_id`
    or `next_turn_id`, if the edit issued identifiers."""

    changed = list(transcript.turns)
    changed[index : index + count] = turns
    return replace(transcript, turns=in_start_order(changed), **counters)


# ---------------------------------------------------------------------------
# From retyped text to runs of words
# ---------------------------------------------------------------------------


def align(old: Sequence[str], new: Sequence[str]) -> list[tuple[int, int, tuple[str, ...]]]:
    """Returns the smallest replacements that turn the words `old` into
    `new`.

    A replacement is a run (first, count, texts): `count` old words from
    index `first` become `texts`. The runs are in order and share no
    words, and every word outside them is written the same in both.

    Two words are the same word when they have the same letters:
    punctuation and case are not compared. A word that is only written
    differently is a run of its own, of one word. Where a stretch of words
    differs, it is cut further by looking at letters, so that "alot in to"
    → "a lot into" comes out as one word becoming two and two becoming
    one, not as three words becoming three others."""

    old_letters = [letters(word) for word in old]
    new_letters = [letters(word) for word in new]
    prefix = 0
    while prefix < min(len(old), len(new)) and old_letters[prefix] == new_letters[prefix]:
        prefix += 1
    suffix = 0
    while (
        suffix < min(len(old), len(new)) - prefix
        and old_letters[len(old) - 1 - suffix] == new_letters[len(new) - 1 - suffix]
    ):
        suffix += 1
    matcher = SequenceMatcher(
        None, old_letters[prefix : len(old) - suffix], new_letters[prefix : len(new) - suffix], autojunk=False
    )
    stretches = [("equal", 0, prefix, 0, prefix)]
    stretches += [
        (tag, prefix + old_from, prefix + old_to, prefix + new_from, prefix + new_to)
        for tag, old_from, old_to, new_from, new_to in matcher.get_opcodes()
    ]
    stretches.append(("equal", len(old) - suffix, len(old), len(new) - suffix, len(new)))

    runs: list[tuple[int, int, tuple[str, ...]]] = []
    for tag, old_from, old_to, new_from, new_to in stretches:
        if tag == "equal":
            for old_at, new_at in zip(range(old_from, old_to), range(new_from, new_to)):
                if old[old_at] != new[new_at]:
                    runs.append((old_at, 1, (new[new_at],)))
            continue
        for piece_old_from, piece_old_to, piece_new_from, piece_new_to in _cut_by_letters(
            old[old_from:old_to], new[new_from:new_to]
        ):
            runs.append(
                (
                    old_from + piece_old_from,
                    piece_old_to - piece_old_from,
                    tuple(new[new_from + piece_new_from : new_from + piece_new_to]),
                )
            )
    return runs


def _cut_by_letters(old: Sequence[str], new: Sequence[str]) -> list[tuple[int, int, int, int]]:
    """Cuts "these old words became these new words" into smaller such
    statements, as (old from, old to, new from, new to).

    An old and a new word belong together when one is a retyping of the
    other (they share at least half of the longer one's letters, in the
    same order) or a part of it (all of the shorter one's letters). Words
    that belong together, directly or through others, form one piece. Old
    words that lie between two pieces form a piece of their own, with the
    new words that lie there.

    No piece has new words only. The old words as a whole became the new
    words, so no new word came from nothing: a new word that belongs with
    no old word joins the piece before it, or the piece after it if there
    is none before."""

    if not old or not new or (len(old) == 1 and len(new) == 1):
        return [(0, len(old), 0, len(new))]

    old_letters, old_owner = _letter_stream(old)
    new_letters, new_owner = _letter_stream(new)
    shared: dict[tuple[int, int], int] = {}
    matcher = SequenceMatcher(None, old_letters, new_letters, autojunk=False)
    for old_at, new_at, size in matcher.get_matching_blocks():
        for offset in range(size):
            pair = (old_owner[old_at + offset], new_owner[new_at + offset])
            if pair[0] >= 0 and pair[1] >= 0:
                shared[pair] = shared.get(pair, 0) + 1

    # [old first, old last, new first, new last], each growing as links arrive.
    blocks: list[list[int]] = []
    for (old_index, new_index), count in sorted(shared.items()):
        sizes = (len(letters(old[old_index])), len(letters(new[new_index])))
        if count < min(sizes) and 2 * count < max(sizes):
            continue
        if blocks and (old_index <= blocks[-1][1] or new_index <= blocks[-1][3]):
            blocks[-1][1] = max(blocks[-1][1], old_index)
            blocks[-1][3] = max(blocks[-1][3], new_index)
        else:
            blocks.append([old_index, old_index, new_index, new_index])

    pieces: list[tuple[int, int, int, int]] = []
    old_done = new_done = 0
    for old_first, old_last, new_first, new_last in blocks:
        if old_first > old_done:
            pieces.append((old_done, old_first, new_done, new_first))
        elif pieces:
            pieces[-1] = (*pieces[-1][:3], new_first)
        else:
            new_first = new_done
        pieces.append((old_first, old_last + 1, new_first, new_last + 1))
        old_done, new_done = old_last + 1, new_last + 1
    if old_done < len(old):
        pieces.append((old_done, len(old), new_done, len(new)))
    else:
        pieces[-1] = (*pieces[-1][:3], len(new))
    return pieces


def _letter_stream(words: Sequence[str]) -> tuple[list[str], list[int]]:
    """The letters of the words one after another, with a separator between
    words, and for each position the index of the word it came from (-1 for
    a separator)."""

    stream: list[str] = []
    owner: list[int] = []
    for index, word in enumerate(words):
        if index:
            stream.append(" ")
            owner.append(-1)
        for letter in letters(word):
            stream.append(letter)
            owner.append(index)
    return stream, owner


# ---------------------------------------------------------------------------
# Replacing words inside one turn
# ---------------------------------------------------------------------------


class _Rewrite:
    """The words of one turn while they are being replaced, with a record of
    what happened to them."""

    def __init__(self, words: Sequence[Word], next_word_id: WordId) -> None:
        self.original = tuple(words)
        self.words = list(words)
        self.next_word_id = next_word_id
        self.replaced: Replaced = {}

    @property
    def unchanged(self) -> bool:
        return len(self.words) == len(self.original) and all(
            now is before for now, before in zip(self.words, self.original)
        )

    def turns_like(self, turn: Turn) -> list[Turn]:
        """The turn with the new words, or nothing if none are left."""

        return [replace(turn, words=tuple(self.words))] if self.words else []

    def replace(self, first: int, count: int, texts: Sequence[str]) -> None:
        """Puts `texts` in place of `count` words, starting at the word at
        index `first`. With no old words it inserts, and with no new words
        it deletes."""

        old = self.words[first : first + count]
        if len(texts) == count:
            new = [self._retyped(word, text) for word, text in zip(old, texts)]
        elif not texts:
            new = []
            for word in old:
                self.replaced[word.id] = ()
        elif old:
            new = self._instead_of(old, texts, self._ceiling(first + count))
        else:
            new = self._inserted(first, texts)
        self.words[first : first + count] = new

    def _retyped(self, word: Word, text: str) -> Word:
        if text == word.text:
            return word
        if letters(text) == letters(word.text):
            return replace(word, text=text)
        return replace(word, text=text, confidence=None, author=Author.HUMAN, alternatives=())

    def _instead_of(self, old: Sequence[Word], texts: Sequence[str], ceiling: float) -> list[Word]:
        start = old[0].start
        end = max(start, min(max(word.end for word in old), ceiling))
        origin = tuple(dict.fromkeys(source for word in old for source in word.origin))
        new = self._new_words(texts, divide_time(start, end, texts), origin)
        for word in old:
            self.replaced[word.id] = tuple(created.id for created in new)
        return new

    def _inserted(self, at: int, texts: Sequence[str]) -> list[Word]:
        previous = self.words[at - 1] if at > 0 else None
        following = self.words[at] if at < len(self.words) else None
        if previous is None and following is None:
            raise EditError("a turn without words cannot be typed into")

        if not any(letters(text) for text in texts):
            # Nothing that is heard, such as a dash: it takes no time.
            if previous is not None:
                moment = min(previous.end, self._ceiling(at))
            else:
                moment = self._ceiling(at)
            return self._new_words(texts, [(moment, moment)] * len(texts), ())

        if previous and following and following.start - previous.end >= MINIMUM_SILENCE:
            shares = divide_time(previous.end, following.start, texts)
            return self._new_words(texts, shares, ())

        if previous and (following is None or previous.end > previous.start):
            # No silence to use: the word before gives up part of its time.
            end = max(previous.start, min(previous.end, self._ceiling(at)))
            shares = divide_time(previous.start, end, [previous.text, *texts])
            self.words[at - 1] = replace(previous, end=shares[0][1])
            return self._new_words(texts, shares[1:], ())

        # At the start of a turn the word after does the same.
        following = self.words[at]
        end = max(following.start, min(following.end, self._ceiling(at + 1)))
        shares = divide_time(following.start, end, [*texts, following.text])
        self.words[at] = replace(following, start=shares[-1][0], end=max(following.end, shares[-1][0]))
        return self._new_words(texts, shares[:-1], ())

    def _ceiling(self, index: int) -> float:
        """The start of the word at `index`: no word placed before it may
        start later than that."""

        return self.words[index].start if index < len(self.words) else math.inf

    def _new_words(
        self,
        texts: Sequence[str],
        times: Sequence[tuple[float, float]],
        origin: tuple[WordId, ...],
    ) -> list[Word]:
        created = []
        for text, (start, end) in zip(texts, times):
            created.append(Word(self.next_word_id, text, start, end, None, Author.HUMAN, origin))
            self.next_word_id += 1
        return created
