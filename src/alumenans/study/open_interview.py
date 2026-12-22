"""The interview that is open in the window, and everything a user can do
to it.

Each action makes a new `Interview` from the current one, writes it to the
interview file, and returns an `Update`: what a frontend has to be told.
The interview in memory and the one in the file are therefore always the
same.

Undo and redo last as long as the interview is open.

Personal data is searched for only when the anonymization tab asks, and the
findings are kept for as long as the text stays the same: what the user
does in that tab changes decisions, not the text. What the user does there
is said of a group of the key (`alumenans.detection.groups`), named by the
key that the frontend was given for it.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Callable, Sequence

from alumenans import rendering
from alumenans.detection import groups
from alumenans.detection.findings import Evidence, detect, open_findings
from alumenans.detection.groups import Group
from alumenans.document import interview as actions
from alumenans.document.editing import EditError, SetSpeaker
from alumenans.document.interview import PERSONAL_DATA, EntityId, Interview
from alumenans.document.transcript import Span, Transcript, TurnId
from alumenans.languages import Language
from alumenans.storage.interview_store import Details, InterviewStore


class StaleRevision(Exception):
    """The frontend asked for a change to an interview that it no longer
    shows. It should take the current one and let the user try again."""


class OpenFindings(Exception):
    """The anonymized text was asked for while places are undecided: it
    would carry real names. `count` says how many."""

    def __init__(self, count: int) -> None:
        super().__init__(count)
        self.count = count


class Tab(StrEnum):
    """A tab of an interview. The interview file remembers the tab that
    the interview was left on. Every step is made in the proofreading tab
    or in the anonymization tab, and undo takes a step back only in the
    tab where the user can see it."""

    PROOFREADING = "proofreading"
    ANONYMIZATION = "anonymization"
    EXPORT = "export"


@dataclass(frozen=True)
class Update:
    """What a frontend that shows the interview `before` has to be told
    to show the open interview as it is.

    After a step, `before` is the interview that the step was made on.
    For a frontend that shows nothing yet, it is an empty interview. It is
    the same as `after` when the text did not change but something else
    here is new, such as the groups after a search."""

    before: Interview
    after: Interview
    # The groups of the anonymization key of `after`. None while its text
    # has not been searched for personal data as it stands.
    groups: tuple[Group, ...] | None
    # The tab of the step that undo would take back, and of the step that
    # redo would make again. None if there is no such step.
    undo: Tab | None
    redo: Tab | None
    # The key of the group that the call was about.
    about: str | None = None
    # Undo or redo was asked in a tab where its step cannot be seen: the
    # tab to show. Nothing was changed.
    switch: Tab | None = None


class OpenInterview:
    """The window calls from a new thread each time, so every method lets
    one caller in at a time.

    The methods that change the interview take the revision that the
    frontend was showing when the user acted, and raise StaleRevision if
    the interview has moved on. They raise EditError for a change that
    does not fit the interview. In both cases nothing changes."""

    def __init__(self, store: InterviewStore, interview: Interview, language: Language) -> None:
        self._store = store
        self._language = language
        self._value = interview
        # The earlier and the later interviews, each with the tab that its
        # step was made in.
        self._undo: list[tuple[Interview, Tab]] = []
        self._redo: list[tuple[Interview, Tab]] = []
        # The last search for personal data, and the transcript it read.
        self._found: tuple[Transcript, list[Evidence]] | None = None
        self._lock = threading.Lock()

    @property
    def value(self) -> Interview:
        return self._value

    # -- the file --------------------------------------------------------------

    @property
    def path(self) -> Path:
        return self._store.path

    def details(self) -> Details | None:
        with self._lock:
            return self._store.details()

    def set_stage(self, stage: Tab) -> None:
        """Remembers the tab that the interview is on. This is not a step:
        undo does not take it back."""

        with self._lock:
            self._store.set_stage(stage)

    def set_export_name(self, name: str) -> None:
        with self._lock:
            self._store.set_export_name(name)

    def remember_export(self, revision: int, file: str) -> None:
        """The anonymized text of that revision was saved as `file`."""

        with self._lock:
            self._store.remember_export(revision, file)

    def given_away(self, name: str) -> list[str]:
        """Returns the words of `name` that would give away what the
        interview masks (see `rendering.given_away`)."""

        return rendering.given_away(self._value, self._language, name)

    def close(self) -> None:
        with self._lock:
            self._store.close()

    def whole(self) -> Update:
        """Returns the update for a frontend that shows nothing of the
        interview yet."""

        with self._lock:
            return self._update(Interview())

    # -- what a person can do ------------------------------------------------

    def retext(self, revision: int, turn_id: TurnId, text: str) -> Update:
        """The person typed in a turn; `text` is what it reads now. The
        page saves a turn each time the person stops typing for a moment,
        and each save is a step for undo."""

        return self._act(revision, lambda interview: actions.retext(interview, turn_id, text), Tab.PROOFREADING)

    def replace(self, revision: int, replacements: Sequence[tuple[Span, str]]) -> Update:
        """Puts new text in place of each span, as one step: accepting a
        suggestion, or the same correction in many places."""

        return self._act(
            revision, lambda interview: actions.replace_spans(interview, replacements), Tab.PROOFREADING
        )

    def split(self, revision: int, turn_id: TurnId, before: str, after: str) -> Update:
        """Cuts a turn in two where the caret is: `before` and `after` are
        its text on either side. The caret may be inside a word, and the
        text may hold typing that was not saved yet."""

        return self._act(
            revision, lambda interview: actions.split_at(interview, turn_id, before, after), Tab.PROOFREADING
        )

    def merge(self, revision: int, turn_id: TurnId) -> Update:
        """Joins a turn to the one before it, which must be by the same
        speaker."""

        return self._act(
            revision, lambda interview: actions.merge_into_previous(interview, turn_id), Tab.PROOFREADING
        )

    def set_speaker(self, revision: int, turn_id: TurnId, speaker: int) -> Update:
        """Gives a whole turn to another speaker."""

        return self._act(
            revision, lambda interview: actions.edit(interview, SetSpeaker(turn_id, speaker)), Tab.PROOFREADING
        )

    def set_topic(self, revision: int, turn_id: TurnId, title: str) -> Update:
        """A topic begins at a turn; `title` may be empty."""

        return self._act(
            revision, lambda interview: actions.set_topic(interview, turn_id, title), tab=Tab.PROOFREADING
        )

    def remove_topic(self, revision: int, turn_id: TurnId) -> Update:
        return self._act(
            revision, lambda interview: actions.remove_topic(interview, turn_id), tab=Tab.PROOFREADING
        )

    def undo(self, tab: str | None = None) -> Update:
        """Takes back the last step. `tab` is the tab that the user is in.

        If the step cannot be seen in that tab, nothing changes, and the
        update names the tab to show as `switch`; asked again from there,
        the step is taken back. The update names, as `about`, the first
        group of the anonymization key that the step changed."""

        with self._lock:
            return self._restore(self._undo, self._redo, tab)

    def redo(self, tab: str | None = None) -> Update:
        with self._lock:
            return self._restore(self._redo, self._undo, tab)

    # -- anonymization --------------------------------------------------------

    def anonymization(self, fresh: bool = False) -> Update:
        """Searches the text for personal data unless it was searched already;
        `fresh` asks for a new search of the same text, after something
        that the search depends on has changed. The search takes seconds
        and lets other callers in meanwhile."""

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
        """Masks a group: under this pseudonym, or with none under the one
        it had or the one worked out for it."""

        return self._decide(revision, groups.mask, group, pseudonym)

    def leave_visible(self, revision: int, group: str) -> Update:
        return self._decide(revision, groups.leave_visible, group)

    def take_in(self, revision: int, group: str) -> Update:
        """Fixes the new places a saved group shows in it."""

        return self._decide(revision, groups.take_in, group)

    def set_category(self, revision: int, group: str, category: str) -> Update:
        return self._decide(revision, groups.set_category, group, category)

    def join(self, revision: int, group: str, into: str) -> Update:
        """Two groups are one; `into` keeps its category and decision."""

        return self._decide(revision, groups.join, group, into)

    def rename(self, revision: int, group: str, name: str) -> Update:
        """The person's own name for a group; blank gives it back the name
        taken from the text."""

        return self._decide(revision, groups.rename, group, name)

    def move_out(self, revision: int, place: str) -> Update:
        """Moves a place out of its group: it is free again, and the
        grouping says where it shows."""

        return self._decide(revision, groups.move_out, place)

    def move_place(self, revision: int, place: str, into: str) -> Update:
        """Puts a place into the group `into`."""

        return self._decide(revision, groups.move_place, place, into)

    def mark(self, revision: int, span: Span, category: str) -> Update:
        """The person marks words the program did not find, here and
        wherever else they stand: they name an entity that reads alike, or
        a new one, which is masked."""

        def change(interview: Interview) -> tuple[Interview, EntityId]:
            marked = groups.mark(interview, span, category, self._language)
            [entity] = [mention.entity for mention in marked.mentions if mention.span == span]
            return marked, entity

        return self._act(revision, change, tab=Tab.ANONYMIZATION)

    def dismiss(self, revision: int, spans: Sequence[Span], of: str) -> Update:
        """The person's "no" to what the program said about each span: a
        kind of proofreading flag, or personal data."""

        if of == PERSONAL_DATA:
            return self._act(
                revision,
                lambda interview: groups.dismiss(interview, self._findings(interview), spans),
                tab=Tab.ANONYMIZATION,
            )
        return self._act(
            revision, lambda interview: actions.dismiss(interview, spans, of), tab=Tab.PROOFREADING
        )

    def restore(self, revision: int, spans: Sequence[Span]) -> Update:
        """Takes back the "not personal data" said about each span."""

        return self._act(
            revision, lambda interview: actions.restore(interview, spans), tab=Tab.ANONYMIZATION
        )

    def name_speaker(self, revision: int, speaker: int, name: str) -> Update:
        """The speaker's real name; blank takes it back."""

        return self._act(
            revision,
            lambda interview: actions.name_speaker(interview, speaker, name),
            tab=Tab.PROOFREADING,
        )

    def anonymized_text(self, title: str) -> tuple[str, int]:
        """Returns the interview as anonymized text under `title`, and the
        revision that it is of. Searches the text for personal data first
        if needed. Raises OpenFindings if a place that the search found is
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
                return rendering.text(interview, groups.masks(found), self._language, title), interview.revision

    # -- how ------------------------------------------------------------------

    def _decide(self, revision: int, command: Callable, group: str, *more) -> Update:
        """One of the commands on a group of the key, or on a place."""

        return self._act(
            revision,
            lambda interview: command(interview, self._findings(interview), self._language, group, *more),
            tab=Tab.ANONYMIZATION,
        )

    def _findings(self, interview: Interview) -> list[Evidence]:
        """What the search found in the text of the interview."""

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
        the step, and may also return the entity that the step was about:
        the update then names its group as `about`."""

        with self._lock:
            before = self._value
            if revision != before.revision:
                raise StaleRevision()
            after, about = edit(before), None
            if isinstance(after, tuple):
                after, about = after
            if after is not before:
                # One step, of however many changes it was made.
                after = replace(after, revision=before.revision + 1)
                self._store.save(after, before)
                self._undo.append((before, tab))
                self._redo.clear()
                self._value = after
            return self._update(before, about=about and groups.entity_key(about))

    def _restore(self, source: list, other: list, tab: str | None) -> Update:
        before = self._value
        if not source:
            return self._update(before)
        earlier, where = source[-1]
        if tab and where != tab:
            return self._update(before, switch=where)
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
        return self._update(before, about=changed and changed.key)

    def _groups(self) -> tuple[Group, ...] | None:
        """The groups of the interview; None while the text has not been
        searched as it stands now."""

        interview = self._value
        if self._found is None or self._found[0] is not interview.transcript:
            return None
        still_open = open_findings(interview, self._found[1])
        return tuple(groups.groups(interview, still_open, self._language))

    def _update(self, before: Interview, about: str | None = None, switch: Tab | None = None) -> Update:
        return Update(
            before,
            self._value,
            self._groups(),
            self._undo[-1][1] if self._undo else None,
            self._redo[-1][1] if self._redo else None,
            about,
            switch,
        )
