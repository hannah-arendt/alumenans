"""The interview that is open in the window, and everything a person can do
to it.

Each action makes a new interview value from the current one, writes it to
the interview file, and reports what the page has to redraw. The interview
in memory and the one in the file are therefore always the same.

Undo and redo last as long as the interview is open.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import Callable, Sequence

from alumenans.document import interview as actions
from alumenans.document.editing import (
    EditError,
    MergeTurns,
    ReplaceWords,
    SetSpeaker,
    SplitTurn,
)
from alumenans.document.interview import Interview
from alumenans.document.transcript import (
    Span,
    Transcript,
    Turn,
    TurnId,
    changed_turns,
    letters,
)
from alumenans.storage.interview_store import InterviewStore


class StaleRevision(Exception):
    """The page asked for a change to an interview it no longer has. It
    should take the current one and let the person try again."""


class OpenInterview:
    """The window calls from a new thread each time, so every method lets
    one caller in at a time.

    The methods that change the interview take the revision the page was
    showing when the person acted, and raise StaleRevision if the interview
    has moved on. They raise EditError for a change that does not fit the
    interview. In both cases nothing changes."""

    def __init__(self, store: InterviewStore, interview: Interview) -> None:
        self._store = store
        self._value = interview
        self._undo: list[Interview] = []
        self._redo: list[Interview] = []
        # The turn the person is typing in, if typing was the last action.
        self._typing: TurnId | None = None
        self._lock = threading.Lock()

    @property
    def value(self) -> Interview:
        return self._value

    @property
    def transcript(self) -> Transcript:
        return self._value.transcript

    def view(self) -> dict:
        """The whole interview, in the form the actions report changes."""

        with self._lock:
            return self._report(Interview())

    # -- what a person can do ------------------------------------------------

    def retext(self, revision: int, turn_id: TurnId, text: str, continues: bool = False) -> dict:
        """The person typed in a turn; `text` is what it reads now.

        The page saves a turn several times while the person is in it.
        `continues` says that this is one more save of the same visit: for
        undo, a visit to a turn is one step."""

        return self._act(
            revision,
            lambda interview: actions.retext(interview, turn_id, text),
            typing=turn_id,
            same_step=continues and self._typing == turn_id,
        )

    def replace(self, revision: int, replacements: Sequence[tuple[Span, str]]) -> dict:
        """Puts new text in place of each span, as one step: accepting a
        suggestion, or the same correction in many places."""

        def edit(interview: Interview) -> Interview:
            for span, text in replacements:
                turn, first, count = _span_in_turn(interview.transcript, span)
                texts = text.split()
                if texts and not any(letters(word) for word in texts):
                    # Only punctuation is left of the words, a comma say. It
                    # goes to the word in front; at the start of a turn it
                    # has nothing to belong to.
                    if first == 0:
                        texts = []
                    else:
                        first -= 1
                        count += 1
                        texts = [turn.words[first].text + "".join(texts)]
                change = ReplaceWords(turn.id, first, count, tuple(texts))
                interview = actions.edit(interview, change)
            return interview

        return self._act(revision, edit)

    def split(self, revision: int, turn_id: TurnId, before: str, after: str) -> dict:
        """Cuts a turn in two where the caret is: `before` and `after` are
        its text on either side. The caret may be inside a word, and the
        text may hold typing that was not saved yet."""

        def edit(interview: Interview) -> Interview:
            at = len(before.split())
            interview = actions.retext(interview, turn_id, f"{before} {after}")
            return actions.edit(interview, SplitTurn(turn_id, at))

        return self._act(revision, edit)

    def merge(self, revision: int, turn_id: TurnId) -> dict:
        """Joins a turn to the one before it, which must be by the same
        speaker."""

        def edit(interview: Interview) -> Interview:
            index = interview.transcript.turn_indexes.get(turn_id)
            if not index:
                raise EditError(f"no turn before turn {turn_id}")
            previous = interview.transcript.turns[index - 1]
            return actions.edit(interview, MergeTurns(previous.id))

        return self._act(revision, edit)

    def set_speaker(self, revision: int, turn_id: TurnId, speaker: int) -> dict:
        """Gives a whole turn to another speaker."""

        return self._act(
            revision, lambda interview: actions.edit(interview, SetSpeaker(turn_id, speaker))
        )

    def dismiss(self, revision: int, span: Span, of: str) -> dict:
        """The person leaves the words of a flag of this kind as they are."""

        return self._act(revision, lambda interview: actions.dismiss(interview, [span], of))

    def set_topic(self, revision: int, turn_id: TurnId, title: str) -> dict:
        """A topic begins at a turn; `title` may be empty."""

        return self._act(revision, lambda interview: actions.set_topic(interview, turn_id, title))

    def remove_topic(self, revision: int, turn_id: TurnId) -> dict:
        return self._act(revision, lambda interview: actions.remove_topic(interview, turn_id))

    def undo(self) -> dict:
        with self._lock:
            return self._restore(self._undo, self._redo)

    def redo(self) -> dict:
        with self._lock:
            return self._restore(self._redo, self._undo)

    # -- how ------------------------------------------------------------------

    def _act(
        self,
        revision: int,
        edit: Callable[[Interview], Interview],
        typing: TurnId | None = None,
        same_step: bool = False,
    ) -> dict:
        with self._lock:
            before = self._value
            if revision != before.revision:
                raise StaleRevision()
            after = edit(before)
            if after is not before:
                self._store.save(after, before)
                if not same_step:
                    self._undo.append(before)
                self._redo.clear()
                self._value = after
                self._typing = typing
            elif typing != self._typing:
                self._typing = None
            return self._report(before)

    def _restore(self, source: list[Interview], other: list[Interview]) -> dict:
        before = self._value
        self._typing = None
        if source:
            # A new revision, so that the page can tell this interview from
            # the one that had the same number before.
            after = replace(source[-1], revision=before.revision + 1)
            self._store.save(after, before)
            source.pop()
            other.append(before)
            self._value = after
        return self._report(before)

    def _report(self, before: Interview) -> dict:
        """What differs from `before`, for the page: the turns to draw
        again, and the order of all turns, which also says which are gone.
        The topic marks are few and are sent whole, as (turn, title)."""

        interview = self._value
        transcript = interview.transcript
        changed, _ = changed_turns(before.transcript, transcript)
        return {
            "revision": interview.revision,
            "order": [turn.id for turn in transcript.turns],
            "changed": [_for_page(transcript.turn(turn_id)) for turn_id in changed],
            "topics": sorted(interview.topics.items()),
            "can_undo": bool(self._undo),
            "can_redo": bool(self._redo),
        }


def _for_page(turn: Turn) -> dict:
    return {
        "id": turn.id,
        "speaker": turn.speaker,
        "start": turn.start,
        "end": turn.end,
        "words": [
            {"id": word.id, "text": word.text, "start": word.start, "end": word.end}
            for word in turn.words
        ],
    }


def _span_in_turn(transcript: Transcript, span: Span) -> tuple[Turn, int, int]:
    """The turn a span lies in, the index of its first word there, and the
    number of words."""

    first = transcript.positions.get(span[0])
    last = transcript.positions.get(span[1])
    if first is None or last is None or first[0] != last[0] or last[1] < first[1]:
        raise EditError(f"words {span[0]}..{span[1]} are not a run inside one turn")
    return transcript.turns[first[0]], first[1], last[1] - first[1] + 1

