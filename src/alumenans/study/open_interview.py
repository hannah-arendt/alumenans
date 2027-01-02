"""The interview that the user is working on: the handle that holds its open
interview file.

Each step makes a new `Interview` from the current one, saves it to the
interview file, and returns an `Update`. The interview in memory and the
interview in the file are therefore always the same.

The undo history lasts as long as the interview is open.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Sequence

from alumenans.anonymization import groups, masking
from alumenans.anonymization.findings import Evidence, detect, open_findings
from alumenans.anonymization.groups import Group
from alumenans.document import interview as actions
from alumenans.document.editing import EditError
from alumenans.document.interview import EntityId, Hint, Interview
from alumenans.document.transcript import Span, Transcript, TurnId, Word, WordId
from alumenans.languages import Language
from alumenans.storage.interview_store import Details, InterviewStore

if TYPE_CHECKING:
    from alumenans.document.speech_table import SpeechTable
    from alumenans.transcription.decoding import OtherWording


class StaleRevision(Exception):
    """Raised when a step is asked for with a revision that is not the
    current revision of the interview. The caller should take the current
    interview and let the user try again."""


class OpenFindings(Exception):
    """Raised when the anonymized text is asked for while the user has not
    decided about every occurrence that the search found. Such a text could
    contain real names. `count` is the number of undecided occurrences."""

    def __init__(self, count: int) -> None:
        super().__init__(count)
        self.count = count


class Tab(StrEnum):
    """A tab of an interview. The interview file remembers the tab that
    the interview was left on. Every step is made in the proofreading tab
    or in the anonymization tab, and the undo history remembers the tab of
    each step."""

    PROOFREADING = "proofreading"
    ANONYMIZATION = "anonymization"
    EXPORT = "export"


@dataclass(frozen=True)
class Update:
    """The result of a step on the open interview: the interview before
    and after it, the undo history after it, and the groups of personal
    data after it.

    A call that makes no step also returns an update. After a search for
    personal data, `before` is the same as `after`. When the whole
    interview is asked for (`OpenInterview.whole`), `before` is an empty
    interview."""

    # -- the interview --
    before: Interview
    after: Interview

    # -- the undo history --
    # The tab in which the step that undo would take back was made, and
    # the tab of the step that redo would make again. None if there is no
    # such step. An undo button needs them, to say where its step is.
    undo_tab: Tab | None
    redo_tab: Tab | None

    # -- the groups of personal data --
    # The groups of `after`. None while its text has not been searched for
    # personal data as it stands.
    groups: tuple[Group, ...] | None
    # The key of the group that the step made or changed. A group gets
    # another key when it is first saved, so this is how the same group
    # is found again after the step.
    changed_group: str | None = None


class OpenInterview:
    """An interview that is open for work: the current `Interview`, the
    open interview file, the undo history, and what was computed for the
    interview and is not stored: the findings of personal data and the
    other wordings of words.

    It may be used from several threads: every method lets one caller in
    at a time.

    A method that makes a step takes the revision of the interview that
    the user was looking at. It raises StaleRevision if that is not the
    current revision, and EditError if the step does not fit the
    interview. In both cases nothing changes."""

    def __init__(self, store: InterviewStore, interview: Interview, language: Language) -> None:
        self._store = store
        self._language = language
        self._value = interview
        # The undo stack and the redo stack. An entry is the interview to
        # go back (or forward) to, and the tab of the step that this takes
        # back (or makes again).
        self._undo: list[tuple[Interview, Tab]] = []
        self._redo: list[tuple[Interview, Tab]] = []
        # The findings of the last search for personal data, with the
        # transcript that was searched.
        self._found: tuple[Transcript, list[Evidence]] | None = None
        # The table of the speech model, once it was read from the file,
        # with the time at which the speech model heard each of its words,
        # and the other wordings that were computed from the table, by word.
        self._table: SpeechTable | None = None
        self._table_read = False
        self._heard: dict[WordId, tuple[float, float]] = {}
        self._wordings: dict[WordId, tuple[OtherWording, ...]] = {}
        self._lock = threading.Lock()

    @property
    def value(self) -> Interview:
        """The interview as it is now."""

        return self._value

    # -- the file --------------------------------------------------------------

    @property
    def path(self) -> Path:
        """The path of the interview file."""

        return self._store.path

    def details(self) -> Details:
        """Returns the details that the interview file stores beside the
        interview, such as its name and the tab that it was left on."""

        with self._lock:
            return self._store.details()

    def set_stage(self, stage: Tab) -> None:
        """Stores the tab that the user is on, so that the interview opens
        there next time. This is not a step, so undo does not take it back."""

        with self._lock:
            self._store.set_stage(stage)

    def set_export_name(self, name: str) -> None:
        """Stores the name that the exported files of the interview carry."""

        with self._lock:
            self._store.set_export_name(name)

    def remember_export(self, revision: int, file: str) -> None:
        """Records that the anonymized text of the revision `revision` was
        saved as the file `file`."""

        with self._lock:
            self._store.remember_export(revision, file)

    def given_away(self, name: str) -> list[str]:
        """Returns the words of `name` that are masked in the interview. A
        file with such a word in its name would reveal it. See
        `masking.given_away`."""

        return masking.given_away(self._value, self._language, name)

    def close(self) -> None:
        """Closes the interview file."""

        with self._lock:
            self._store.close()

    def whole(self) -> Update:
        """Returns an update whose `before` is an empty interview, so that
        every turn counts as changed."""

        with self._lock:
            return self._update(Interview())

    # -- steps on the text -----------------------------------------------------

    def retext(self, revision: int, turn_id: TurnId, text: str) -> Update:
        """Replaces the text of a turn with `text`."""

        return self._act(revision, lambda interview: actions.retext(interview, turn_id, text), Tab.PROOFREADING)

    def split(self, revision: int, turn_id: TurnId, before: str, after: str) -> Update:
        """Splits a turn in two. `before` and `after` are the texts of the
        two new turns. Together they need not be the text that the turn
        has now: the user may have typed in the turn since it was last
        saved, and the cut may be inside a word."""

        return self._act(
            revision, lambda interview: actions.split_at(interview, turn_id, before, after), Tab.PROOFREADING
        )

    def merge(self, revision: int, turn_id: TurnId) -> Update:
        """Joins a turn to the turn before it. Both must be by the same
        speaker."""

        return self._act(
            revision, lambda interview: actions.merge_into_previous(interview, turn_id), Tab.PROOFREADING
        )

    def set_speaker(self, revision: int, turn_id: TurnId, speaker: int) -> Update:
        """Assigns a whole turn to another speaker."""

        return self._act(
            revision, lambda interview: actions.set_speaker(interview, turn_id, speaker), Tab.PROOFREADING
        )

    def set_topic(self, revision: int, turn_id: TurnId, title: str) -> Update:
        """Marks a turn as the beginning of a topic. `title` may be empty."""

        return self._act(
            revision, lambda interview: actions.set_topic(interview, turn_id, title), tab=Tab.PROOFREADING
        )

    def remove_topic(self, revision: int, turn_id: TurnId) -> Update:
        """Removes the topic mark from a turn."""

        return self._act(
            revision, lambda interview: actions.remove_topic(interview, turn_id), tab=Tab.PROOFREADING
        )

    def undo(self) -> Update:
        """Takes back the last step, if there is one. `changed_group` of
        the update is the first group that is different afterwards."""

        with self._lock:
            return self._restore(self._undo, self._redo)

    def redo(self) -> Update:
        """Makes again the step that was last taken back, if there is one."""

        with self._lock:
            return self._restore(self._redo, self._undo)

    # -- other wordings ---------------------------------------------------------

    def other_wordings(self, word: Word) -> tuple[OtherWording, ...]:
        """Returns the other wordings that the speech model considered
        for a word of the interview, most probable first. They are
        computed from the table of the speech model when they are first
        asked for, and kept while the interview is open.

        A word has none if the user changed its letters, and no word has
        any if the interview has no table."""

        if word.confidence is None:
            return ()
        with self._lock:
            if not self._table_read:
                self._table, self._table_read = self._store.speech_table(), True
                if self._table is not None:
                    self._heard = {heard.id: (heard.start, heard.end) for heard in self._store.machine().words()}
            table = self._table
            found = self._wordings.get(word.id)
        if table is None:
            return ()
        if found is None:
            # This module is loaded when it is first needed, because it
            # imports numpy.
            from alumenans.transcription import decoding

            # A word that has a confidence is a word of the speech model,
            # with the wording that the model gave it. Its time may have
            # changed since, because a word typed beside it takes part of
            # it, so the table is read at the time the model heard it.
            found = decoding.other_wordings(table, *self._heard[word.id], word.text)
            with self._lock:
                self._wordings[word.id] = found
        return found

    # -- personal data ----------------------------------------------------------

    def anonymization(self, fresh: bool = False) -> Update:
        """Searches the text for personal data, and returns an update with
        the groups. The search is skipped if the text has not changed
        since the last search, unless `fresh` is true. A search takes
        seconds, and other callers are let in while it runs."""

        with self._lock:
            transcript = self._value.transcript
            found = None if fresh else self._found
        if found is None or found[0] is not transcript:
            findings = detect(transcript, self._language)
            with self._lock:
                self._found = (transcript, findings)
        with self._lock:
            return self._update(self._value)

    def mask(self, revision: int, group: str, pseudonym: str | None) -> Update:
        """Masks a group. If `pseudonym` is given, the group is masked
        under it. Otherwise the group keeps the pseudonym that it had, or
        gets the one that is worked out for it."""

        return self._decide(revision, groups.mask, group, pseudonym)

    def leave_visible(self, revision: int, group: str) -> Update:
        """Leaves a group visible: its occurrences stay in the anonymized text
        as they are."""

        return self._decide(revision, groups.leave_visible, group)

    def take_in(self, revision: int, group: str) -> Update:
        """Fixes every free occurrence of a group in the group's entity, so
        that the user's decision about the group covers it. A group that
        was not saved yet is saved, and is masked."""

        return self._decide(revision, groups.take_in, group)

    def set_category(self, revision: int, group: str, category: str) -> Update:
        """Changes the category of a group, such as person or place."""

        return self._decide(revision, groups.set_category, group, category)

    def join(self, revision: int, group: str, into: str) -> Update:
        """Merges the group `group` into the group `into`. The merged
        group has the category and the decision of `into`, and the occurrences
        of both."""

        return self._decide(revision, groups.join, group, into)

    def rename(self, revision: int, group: str, name: str) -> Update:
        """Gives a group a name that the user chose. An empty name gives
        the group back the name that is taken from the text."""

        return self._decide(revision, groups.rename, group, name)

    def move_out(self, revision: int, occurrence: str) -> Update:
        """Moves an occurrence out of its group. The occurrence is free again,
        and the grouping decides which group it appears in."""

        return self._decide(revision, groups.move_out, occurrence)

    def move_occurrence(self, revision: int, occurrence: str, into: str) -> Update:
        """Moves an occurrence into the group `into`, and fixes it there."""

        return self._decide(revision, groups.move_occurrence, occurrence, into)

    def mark(self, revision: int, span: Span, category: str) -> Update:
        """Marks words that the search did not find as personal data of
        `category`. Every other occurrence of the same words is marked too.
        The occurrences are fixed in the entity of this category that they
        read alike with. If there is none, they make a new entity, which is
        masked."""

        return self._act(
            revision,
            lambda interview: groups.mark(interview, span, category, self._language),
            tab=Tab.ANONYMIZATION,
        )

    def dismiss(self, revision: int, spans: Sequence[Span], of: Hint) -> Update:
        """Records that the user disagrees with a hint about each span.
        `of` is the kind of hint: a proofreading flag, or a finding of the
        search for personal data."""

        if of == Hint.PERSONAL_DATA:
            return self._act(
                revision,
                lambda interview: groups.dismiss(interview, self._findings(interview), spans),
                tab=Tab.ANONYMIZATION,
            )
        return self._act(
            revision, lambda interview: actions.dismiss(interview, spans, of), tab=Tab.PROOFREADING
        )

    def restore(self, revision: int, spans: Sequence[Span]) -> Update:
        """Takes back the user's "this is not personal data" for each span."""

        return self._act(
            revision, lambda interview: actions.restore(interview, spans), tab=Tab.ANONYMIZATION
        )

    def name_speaker(self, revision: int, speaker: int, name: str) -> Update:
        """Stores the real name of a speaker. An empty name removes it."""

        return self._act(
            revision,
            lambda interview: actions.name_speaker(interview, speaker, name),
            tab=Tab.PROOFREADING,
        )

    def anonymized_text(self, title: str) -> tuple[str, int]:
        """Returns the interview as anonymized text under `title`, and the
        revision that it is of. Searches the text for personal data first if
        needed. Raises OpenFindings if an occurrence that the search found is
        still undecided."""

        while True:
            self.anonymization()
            with self._lock:
                interview = self._value
                found = self._groups()
                if found is None:
                    # The text changed while it was being searched.
                    continue
                left = sum(len(group.free) for group in found)
                if left:
                    raise OpenFindings(left)
                return masking.text(interview, groups.masks(found), self._language, title), interview.revision

    # -- internals ---------------------------------------------------------------

    def _decide(self, revision: int, command: Callable, group: str, *more) -> Update:
        """Makes a step with one of the commands of `anonymization.groups`.
        `group` is the key of a group, or the key of an occurrence for a
        command on an occurrence."""

        return self._act(
            revision,
            lambda interview: command(interview, self._findings(interview), self._language, group, *more),
            tab=Tab.ANONYMIZATION,
        )

    def _findings(self, interview: Interview) -> list[Evidence]:
        """Returns the findings of the search in the text of `interview`.
        Raises EditError if that text has not been searched."""

        if self._found is None or self._found[0] is not interview.transcript:
            raise EditError("the text has not been searched as it stands")
        return self._found[1]

    def _act(
        self,
        revision: int,
        edit: Callable[[Interview], Interview | tuple[Interview, EntityId]],
        tab: Tab,
    ) -> Update:
        """Makes one step, in `tab`. `edit` returns the interview after
        the step, and may also return the entity that the step made or
        changed: the update then names its group as `changed_group`."""

        with self._lock:
            before = self._value
            if revision != before.revision:
                raise StaleRevision()
            after, about = edit(before), None
            if isinstance(after, tuple):
                after, about = after
            if after is not before:
                # The whole edit is one step, however many changes it made.
                after = replace(after, revision=before.revision + 1)
                self._store.save(after, before)
                self._undo.append((before, tab))
                self._redo.clear()
                self._value = after
            return self._update(before, None if about is None else groups.entity_key(about))

    def _restore(self, source: list, other: list) -> Update:
        """Goes to the interview on top of the stack `source`, and puts
        the current interview on the stack `other`. With the undo stack
        as `source` this is undo, and with the redo stack it is redo."""

        before = self._value
        if not source:
            return self._update(before)
        earlier, where = source[-1]
        # A new revision, so that the frontend can tell this interview from
        # the one that had the same number before.
        after = replace(earlier, revision=before.revision + 1)
        had = self._groups()
        self._store.save(after, before)
        source.pop()
        other.append((before, where))
        self._value = after
        now = self._groups()
        changed = None if had is None or now is None else groups.differing(had, now)
        return self._update(before, changed and changed.key)

    def _groups(self) -> tuple[Group, ...] | None:
        """Returns the groups of the current interview. Returns None if
        its text has not been searched as it stands."""

        interview = self._value
        if self._found is None or self._found[0] is not interview.transcript:
            return None
        still_open = open_findings(interview, self._found[1])
        return tuple(groups.groups(interview, still_open, self._language))

    def _update(self, before: Interview, changed_group: str | None = None) -> Update:
        """Returns the update from `before` to the interview as it is now."""

        return Update(
            before,
            self._value,
            self._undo[-1][1] if self._undo else None,
            self._redo[-1][1] if self._redo else None,
            self._groups(),
            changed_group,
        )
