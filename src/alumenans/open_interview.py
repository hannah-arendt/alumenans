"""The interview that is open in the window, and everything a person can do
to it.

Each action makes a new interview value from the current one, writes it to
the interview file, and reports what the page has to redraw. The interview
in memory and the one in the file are therefore always the same.

Undo and redo last as long as the interview is open.

Personal data is searched for only when the anonymization tab asks, and the
findings are kept for as long as the text stays the same: what the person
does in that tab changes decisions, not the text. What the person does
there is said of a group of the key (`alumenans.detection.groups`), named
by the key the page was given for it.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path
from typing import Callable, Sequence

from alumenans.document import interview as actions
from alumenans.document.editing import (
    EditError,
    MergeTurns,
    ReplaceWords,
    SetSpeaker,
    SplitTurn,
)
from alumenans import rendering
from alumenans.detection import groups
from alumenans.detection.findings import Evidence, detect, open_findings
from alumenans.detection.groups import Group
from alumenans.document.interview import PERSONAL_DATA, EntityId, Interview
from alumenans.document.transcript import (
    Span,
    Transcript,
    Turn,
    TurnId,
    changed_turns,
    span_words,
)
from alumenans.languages import Language
from alumenans.storage.interview_store import Details, InterviewStore
from alumenans.text import bare, letters


class StaleRevision(Exception):
    """The page asked for a change to an interview it no longer has. It
    should take the current one and let the person try again."""


class OpenFindings(Exception):
    """The anonymized text was asked for while places are undecided: it
    would carry real names. `count` says how many."""

    def __init__(self, count: int) -> None:
        super().__init__(count)
        self.count = count


# Where a step can be seen. Undo does not change what the person is not
# looking at: a step made in the other tab is first shown.
PROOFREADING = "proofreading"
ANONYMIZATION = "anonymization"
# The tabs of an interview: where it can be left, and is opened again.
STAGES = (PROOFREADING, ANONYMIZATION, "export")


class OpenInterview:
    """The window calls from a new thread each time, so every method lets
    one caller in at a time.

    The methods that change the interview take the revision the page was
    showing when the person acted, and raise StaleRevision if the interview
    has moved on. They raise EditError for a change that does not fit the
    interview. In both cases nothing changes."""

    def __init__(self, store: InterviewStore, interview: Interview, language: Language) -> None:
        self._store = store
        self._language = language
        self._value = interview
        # Earlier and later values, each with the tab its step is seen in;
        # None for a change of the text, which both tabs show.
        # The earlier interviews, each with the tab its step was made in.
        self._undo: list[tuple[Interview, str]] = []
        self._redo: list[tuple[Interview, str]] = []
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

    def set_stage(self, stage: str) -> None:
        """The tab the interview is on. Not a step: undo does not take it back."""

        with self._lock:
            self._store.set_stage(stage)

    def set_export_name(self, name: str) -> None:
        with self._lock:
            self._store.set_export_name(name)

    def remember_export(self, revision: int, file: str) -> None:
        """The anonymized text of that revision was saved as `file`."""

        with self._lock:
            self._store.remember_export(revision, file)

    def export(self) -> dict:
        """What was saved of the interview for others, and under what name:
        the name, the words of it that would give away what the interview
        masks, and when and as which file the anonymized text was last
        saved, with whether the interview is still as it was then."""

        with self._lock:
            details = self._store.details()
            return {
                "name": details.export_name,
                "leaks": rendering.given_away(self._value, self._language, details.export_name),
                "saved": details.exported_at and {
                    "at": details.exported_at,
                    "file": details.exported_file,
                    "current": details.exported_revision == self._value.revision,
                },
            }

    def close(self) -> None:
        with self._lock:
            self._store.close()

    @property
    def transcript(self) -> Transcript:
        return self._value.transcript

    def view(self) -> dict:
        """The whole interview, in the form the actions report changes."""

        with self._lock:
            return self._report(Interview())

    # -- what a person can do ------------------------------------------------

    def retext(self, revision: int, turn_id: TurnId, text: str) -> dict:
        """The person typed in a turn; `text` is what it reads now. The
        page saves a turn each time the person stops typing for a moment,
        and each save is a step for undo."""

        return self._act(revision, lambda interview: actions.retext(interview, turn_id, text), PROOFREADING)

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

        return self._act(revision, edit, PROOFREADING)

    def split(self, revision: int, turn_id: TurnId, before: str, after: str) -> dict:
        """Cuts a turn in two where the caret is: `before` and `after` are
        its text on either side. The caret may be inside a word, and the
        text may hold typing that was not saved yet."""

        def edit(interview: Interview) -> Interview:
            at = len(before.split())
            interview = actions.retext(interview, turn_id, f"{before} {after}")
            return actions.edit(interview, SplitTurn(turn_id, at))

        return self._act(revision, edit, PROOFREADING)

    def merge(self, revision: int, turn_id: TurnId) -> dict:
        """Joins a turn to the one before it, which must be by the same
        speaker."""

        def edit(interview: Interview) -> Interview:
            index = interview.transcript.turn_indexes.get(turn_id)
            if not index:
                raise EditError(f"no turn before turn {turn_id}")
            previous = interview.transcript.turns[index - 1]
            return actions.edit(interview, MergeTurns(previous.id))

        return self._act(revision, edit, PROOFREADING)

    def set_speaker(self, revision: int, turn_id: TurnId, speaker: int) -> dict:
        """Gives a whole turn to another speaker."""

        return self._act(
            revision, lambda interview: actions.edit(interview, SetSpeaker(turn_id, speaker)), PROOFREADING
        )

    def set_topic(self, revision: int, turn_id: TurnId, title: str) -> dict:
        """A topic begins at a turn; `title` may be empty."""

        return self._act(
            revision, lambda interview: actions.set_topic(interview, turn_id, title), tab=PROOFREADING
        )

    def remove_topic(self, revision: int, turn_id: TurnId) -> dict:
        return self._act(
            revision, lambda interview: actions.remove_topic(interview, turn_id), tab=PROOFREADING
        )

    def undo(self, tab: str | None = None) -> dict:
        """Takes back the last step. Asked from a tab where that step
        cannot be seen, it changes nothing and replies with `switch`, the
        tab to show; asked again from there, it undoes. The reply names,
        as `about`, the first group of the key that the step changed, so
        that the page can show what was undone."""

        with self._lock:
            return self._restore(self._undo, self._redo, tab)

    def redo(self, tab: str | None = None) -> dict:
        with self._lock:
            return self._restore(self._redo, self._undo, tab)

    # -- anonymization --------------------------------------------------------

    def anonymization(self, fresh: bool = False) -> dict:
        """What the anonymization tab shows, as every reply carries it under
        `anonymization` while the findings are those of the current text.

        Searches the text for personal data unless it was searched already;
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
            return self._report(self._value)

    def mask(self, revision: int, group: str, pseudonym: str | None) -> dict:
        """Masks a group: under this pseudonym, or with none under the one
        it had or the one worked out for it."""

        return self._decide(revision, groups.mask, group, pseudonym)

    def leave_visible(self, revision: int, group: str) -> dict:
        return self._decide(revision, groups.leave_visible, group)

    def take_in(self, revision: int, group: str) -> dict:
        """Fixes the new places a saved group shows in it."""

        return self._decide(revision, groups.take_in, group)

    def set_category(self, revision: int, group: str, category: str) -> dict:
        return self._decide(revision, groups.set_category, group, category)

    def join(self, revision: int, group: str, into: str) -> dict:
        """Two groups are one; `into` keeps its category and decision."""

        return self._decide(revision, groups.join, group, into)

    def rename(self, revision: int, group: str, name: str) -> dict:
        """The person's own name for a group; blank gives it back the name
        taken from the text."""

        return self._decide(revision, groups.rename, group, name)

    def move_out(self, revision: int, place: str) -> dict:
        """Moves a place out of its group: it is free again, and the
        grouping says where it shows."""

        return self._decide(revision, groups.move_out, place)

    def move_place(self, revision: int, place: str, into: str) -> dict:
        """Puts a place into the group `into`."""

        return self._decide(revision, groups.move_place, place, into)

    def mark(self, revision: int, span: Span, category: str) -> dict:
        """The person marks words the program did not find, here and
        wherever else they stand: they name an entity that reads alike, or
        a new one, which is masked."""

        def change(interview: Interview) -> tuple[Interview, EntityId]:
            marked = groups.mark(interview, span, category, self._language)
            [entity] = [mention.entity for mention in marked.mentions if mention.span == span]
            return marked, entity

        return self._act(revision, change, tab=ANONYMIZATION)

    def dismiss(self, revision: int, spans: Sequence[Span], of: str) -> dict:
        """The person's "no" to what the program said about each span: a
        kind of proofreading flag, or personal data."""

        if of == PERSONAL_DATA:
            return self._act(
                revision,
                lambda interview: groups.dismiss(interview, self._findings(interview), spans),
                tab=ANONYMIZATION,
            )
        return self._act(
            revision, lambda interview: actions.dismiss(interview, spans, of), tab=PROOFREADING
        )

    def restore(self, revision: int, spans: Sequence[Span]) -> dict:
        """Takes back the "not personal data" said about each span."""

        return self._act(
            revision, lambda interview: actions.restore(interview, spans), tab=ANONYMIZATION
        )

    def name_speaker(self, revision: int, speaker: int, name: str) -> dict:
        """The speaker's real name; blank takes it back."""

        return self._act(
            revision,
            lambda interview: actions.name_speaker(interview, speaker, name),
            tab=PROOFREADING,
        )

    def anonymized_text(self, title: str) -> tuple[str, int]:
        """The interview as anonymized text under `title`, and the revision
        it is of. Only once no place the search found is left undecided:
        raises OpenFindings otherwise."""

        self.anonymization()
        with self._lock:
            interview = self._value
            found = self._groups()
            if found is None:
                raise StaleRevision()
            left = sum(len(group.free) for group in found)
            if left:
                raise OpenFindings(left)
            return rendering.text(interview, groups.masks(found), self._language, title), interview.revision

    # -- how ------------------------------------------------------------------

    def _decide(self, revision: int, command: Callable, group: str, *more) -> dict:
        """One of the commands on a group of the key, or on a place."""

        return self._act(
            revision,
            lambda interview: command(interview, self._findings(interview), self._language, group, *more),
            tab=ANONYMIZATION,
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
        tab: str,
    ) -> dict:
        """One step, made in `tab`: every step is made in one, and is taken
        back only where the person sees it. `edit` gives the interview
        after it, and may name the entity the step was about: the reply
        names its group as `about`."""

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
            return {**self._report(before), "about": about and f"e{about}"}

    def _restore(self, source: list, other: list, tab: str | None) -> dict:
        before = self._value
        if source:
            earlier, where = source[-1]
            if tab and where != tab:
                return {**self._report(before), "switch": where}
            # A new revision, so that the page can tell this interview from
            # the one that had the same number before.
            after = replace(earlier, revision=before.revision + 1)
            had = self._groups()
            self._store.save(after, before)
            source.pop()
            other.append((before, where))
            self._value = after
            now = self._groups()
            changed = None if had is None or now is None else groups.differing(had, now)
            return {**self._report(before), "about": changed and changed.key}
        return self._report(before)

    def _groups(self) -> list[Group] | None:
        """The groups of the interview; None while the text has not been
        searched as it stands now."""

        interview = self._value
        if self._found is None or self._found[0] is not interview.transcript:
            return None
        still_open = open_findings(interview, self._found[1])
        return groups.groups(interview, still_open, self._language)

    def _report(self, before: Interview) -> dict:
        """What differs from `before`, for the page: the turns to draw
        again, and the order of all turns, which also says which are gone.
        What is small is sent whole: the topic marks as (turn, title), the
        names the person gave the speakers as (speaker, name), what stands
        in front of each speaker's turns in the anonymized text as
        (speaker, label), and what the anonymization tab shows, or none
        while the text has not been searched as it stands now."""

        interview = self._value
        transcript = interview.transcript
        changed, _ = changed_turns(before.transcript, transcript)
        found = self._groups()
        # Before the search the pseudonyms are those of the entities alone.
        masks = groups.masks(groups.groups(interview, (), self._language) if found is None else found)
        return {
            "revision": interview.revision,
            "order": [turn.id for turn in transcript.turns],
            "changed": [_for_page(transcript.turn(turn_id)) for turn_id in changed],
            "topics": sorted(interview.topics.items()),
            "names": sorted((speaker, named.name) for speaker, named in interview.speakers.items()),
            "labels": sorted(
                (speaker, rendering.speaker_label(interview, speaker, masks, self._language))
                for speaker in {turn.speaker for turn in transcript.turns}
            ),
            "anonymization": None if found is None else _view(interview, found, self._language),
            # The tab of the step that undo, and redo, would take next; none
            # when there is no such step.
            "undo": self._undo[-1][1] if self._undo else None,
            "redo": self._redo[-1][1] if self._redo else None,
        }


def _view(interview: Interview, found: list[Group], language: Language) -> dict:
    """The key, for the page: the groups in the order of the text, each
    with its places, and what the person said is not personal data, by
    wording. Spans are (first word, last word)."""

    transcript = interview.transcript
    shown = rendering.replacements(interview, groups.masks(found), language)
    dismissed: dict[str, list[Span]] = {}
    for dismissal in sorted(
        (dismissal for dismissal in interview.dismissals if dismissal.of == PERSONAL_DATA),
        key=lambda dismissal: transcript.positions[dismissal.span[0]],
    ):
        words = span_words(transcript, dismissal.span)
        dismissed.setdefault(bare(" ".join(word.text for word in words)), []).append(dismissal.span)
    return {
        "groups": [
            {
                "key": group.key,
                "at": group.at,
                "category": group.category,
                "name": groups.name(group, language),
                # Whether the person gave the name.
                "named": bool(group.entity and group.entity.name),
                # None for a group nobody saved.
                "decision": None if group.entity is None else "masked" if group.masked else "visible",
                # What it is masked under, or would be, and whether the person typed it.
                "pseudonym": group.pseudonym,
                "typed": bool(group.masked and group.entity.decision.pseudonym),
                "wordings": group.wordings,
                "places": [
                    {
                        "key": place.key,
                        "span": place.span,
                        "speaker": place.speaker,
                        "text": place.text,
                        "fixed": place.fixed,
                        # What stands in the text in its place, if it is masked.
                        "shown": (
                            (shown.get(place.span) if place.span else group.pseudonym)
                            if place.fixed and group.masked
                            else None
                        ),
                    }
                    for place in group.places
                ],
            }
            for group in found
        ],
        "dismissed": [{"text": text, "spans": spans} for text, spans in dismissed.items()],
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
        raise EditError(f"words {span[0]}..{span[1]} are not a run inside one turn", reason="edit.across_turns")
    return transcript.turns[first[0]], first[1], last[1] - first[1] + 1

