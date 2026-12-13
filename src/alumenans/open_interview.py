"""The interview that is open in the window, and everything a person can do
to it.

Each action makes a new interview value from the current one, writes it to
the interview file, and reports what the page has to redraw. The interview
in memory and the one in the file are therefore always the same.

Undo and redo last as long as the interview is open.

Personal data is searched for only when the anonymization tab asks, and the
findings are kept for as long as the text stays the same: what the person
does in that tab changes decisions, not the text.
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
from alumenans.document.interview import (
    PERSON,
    PERSONAL_DATA,
    EntityId,
    Interview,
    Masked,
    Visible,
)
from alumenans.document.transcript import (
    Span,
    Transcript,
    Turn,
    TurnId,
    changed_turns,
)
from alumenans.languages import PSEUDONYM_KEYS, Language
from alumenans.storage.interview_store import Details, InterviewStore
from alumenans.text import letters


class StaleRevision(Exception):
    """The page asked for a change to an interview it no longer has. It
    should take the current one and let the person try again."""


class OpenFindings(Exception):
    """The anonymized text was asked for while findings are undecided: it
    would carry real names. `count` says how many."""

    def __init__(self, count: int) -> None:
        super().__init__(count)
        self.count = count


# Where a step can be seen. Undo does not change what the person is not
# looking at: a step made in the other tab is first shown.
PROOFREADING = "proofreading"
ANONYMIZATION = "anonymization"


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
        self._undo: list[tuple[Interview, str | None]] = []
        self._redo: list[tuple[Interview, str | None]] = []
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

    def save_context(self, guide: str, notes: str) -> None:
        """Saves the guide and the notes the person wrote for this interview."""

        with self._lock:
            self._store.save_context(guide, notes)

    def keep_key_archive(self, archive: bytes, entries: int) -> None:
        with self._lock:
            self._store.save_key_archive(archive, entries)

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

        return self._act(revision, lambda interview: actions.retext(interview, turn_id, text))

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
        tab to show; asked again from there, it undoes."""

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

    def accept(
        self,
        revision: int,
        spans: Sequence[Span],
        entity: EntityId | None,
        category: str = "",
        pseudonym: str | None = None,
    ) -> dict:
        """These words name `entity`; or, without one, a new entity of this
        category, masked under this pseudonym, or with none left visible."""

        def change(interview: Interview) -> Interview:
            if entity is None:
                return actions.add_entity(interview, spans, category, _decision(pseudonym))
            return actions.add_mentions(interview, spans, entity)

        return self._act(revision, change, tab=ANONYMIZATION)

    def mark(self, revision: int, span: Span, category: str) -> dict:
        """The person marks words the program did not find, here and
        wherever else they stand: they name an entity that reads alike, or
        a new one, which is masked."""

        return self._act(
            revision,
            lambda interview: groups.mark(interview, span, category, self._language),
            tab=ANONYMIZATION,
        )

    def dismiss(self, revision: int, spans: Sequence[Span], of: str) -> dict:
        """The person's "no" to what the program said about each span: a
        kind of proofreading flag, or personal data."""

        return self._act(
            revision,
            lambda interview: actions.dismiss(interview, spans, of),
            tab=ANONYMIZATION if of == PERSONAL_DATA else PROOFREADING,
        )

    def remove_mention(self, revision: int, span: Span) -> dict:
        return self._act(
            revision, lambda interview: actions.remove_mention(interview, span), tab=ANONYMIZATION
        )

    def set_category(self, revision: int, entity: EntityId, category: str) -> dict:
        return self._act(
            revision,
            lambda interview: actions.set_category(interview, entity, category),
            tab=ANONYMIZATION,
        )

    def set_pseudonym(self, revision: int, entity: EntityId, pseudonym: str | None) -> dict:
        """None or blank leaves the entity visible."""

        return self._act(
            revision,
            lambda interview: actions.set_decision(interview, entity, _decision(pseudonym)),
            tab=ANONYMIZATION,
        )

    def join_entities(self, revision: int, entity: EntityId, into: EntityId) -> dict:
        return self._act(
            revision,
            lambda interview: actions.join_entities(interview, entity, into),
            tab=ANONYMIZATION,
        )

    def name_speaker(self, revision: int, speaker: int, name: str) -> dict:
        """The speaker's real name; blank takes it back. A name given for
        the first time is a new entity, which is masked."""

        def change(interview: Interview) -> Interview:
            interview = actions.name_speaker(interview, speaker, name)
            named = interview.speakers.get(speaker)
            if named is None or named.entity is not None:
                return interview
            return actions.add_entity(interview, [], PERSON, speakers=[speaker])

        return self._act(revision, change, tab=PROOFREADING)

    def anonymized(self) -> Interview:
        """The interview, once nothing the search found is left undecided:
        what the anonymized text, the key and the export are made from.
        Raises OpenFindings otherwise."""

        self.anonymization()
        with self._lock:
            transcript, findings = self._found
            interview = self._value
            if transcript is not interview.transcript:
                raise StaleRevision()
            left = len(open_findings(interview, findings))
            if left:
                raise OpenFindings(left)
            return interview

    # -- how ------------------------------------------------------------------

    def _act(
        self,
        revision: int,
        edit: Callable[[Interview], Interview],
        tab: str | None = None,
    ) -> dict:
        with self._lock:
            before = self._value
            if revision != before.revision:
                raise StaleRevision()
            after = edit(before)
            if after is not before:
                # One step, of however many changes it was made.
                after = replace(after, revision=before.revision + 1)
                self._store.save(after, before)
                self._undo.append((before, tab))
                self._redo.clear()
                self._value = after
            return self._report(before)

    def _restore(self, source: list, other: list, tab: str | None) -> dict:
        before = self._value
        if source:
            earlier, where = source[-1]
            if tab and where and where != tab:
                return {**self._report(before), "switch": where}
            # A new revision, so that the page can tell this interview from
            # the one that had the same number before.
            after = replace(earlier, revision=before.revision + 1)
            self._store.save(after, before)
            source.pop()
            other.append((before, where))
            self._value = after
        return self._report(before)

    def _anonymization_view(self) -> dict | None:
        """None while the text has not been searched as it stands now."""

        interview = self._value
        if self._found is None or self._found[0] is not interview.transcript:
            return None
        still_open = open_findings(interview, self._found[1])
        return _view(interview, self._groups(), still_open, self._language)

    def _groups(self) -> list[Group]:
        """The groups of the interview. Until the text is searched as it
        stands now, they are the entities alone."""

        interview = self._value
        still_open = []
        if self._found is not None and self._found[0] is interview.transcript:
            still_open = open_findings(interview, self._found[1])
        return groups.groups(interview, still_open, self._language)

    def _report(self, before: Interview) -> dict:
        """What differs from `before`, for the page: the turns to draw
        again, and the order of all turns, which also says which are gone.
        What is small is sent whole: the topic marks as (turn, title), the
        names the person gave the speakers as (speaker, name), what stands
        in front of each speaker's turns in the anonymized text as
        (speaker, label), and what the anonymization tab shows."""

        interview = self._value
        transcript = interview.transcript
        changed, _ = changed_turns(before.transcript, transcript)
        masks = groups.masks(self._groups())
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
            "anonymization": self._anonymization_view(),
            "can_undo": bool(self._undo),
            "can_redo": bool(self._redo),
        }


def _decision(pseudonym: str | None) -> Masked | Visible:
    """What the page means by a pseudonym: none or blank leaves visible."""

    return Masked(pseudonym) if (pseudonym or "").strip() else Visible()


def _view(
    interview: Interview, found: list[Group], still_open: list[Evidence], language: Language
) -> dict:
    """The decisions about personal data and what is still to decide, for
    the page. Spans are (first word, last word)."""

    transcript = interview.transcript
    masks = groups.masks(found)
    shown = rendering.replacements(interview, masks, language)
    wordings = rendering.wordings_by_entity(interview)
    mentioned: dict[EntityId, int] = {}
    for mention in interview.mentions:
        mentioned[mention.entity] = mentioned.get(mention.entity, 0) + 1
    suggested = []
    for group in found:
        spans = tuple(place.span for place in group.places if place.span and not place.fixed)
        if spans:
            suggested.append(
                {
                    "spans": spans,
                    "entity": group.entity and group.entity.id,
                    "category": group.category,
                    # For an entity, what it is masked under, if it is.
                    "pseudonym": masks.get(group.entity.id) if group.entity else group.pseudonym,
                }
            )
    return {
        "mentions": [
            {"span": mention.span, "entity": mention.entity, "shown": shown.get(mention.span)}
            for mention in sorted(
                interview.mentions, key=lambda mention: transcript.positions[mention.span[0]]
            )
        ],
        "open": [
            {"span": finding.span, "category": finding.category}
            for finding in still_open
        ],
        "suggestions": suggested,
        "entities": [
            {
                "id": entity.id,
                "category": entity.category,
                "pseudonym": masks.get(entity.id),
                "wordings": wordings.get(entity.id, []),
                "mentions": mentioned.get(entity.id, 0),
            }
            for entity in interview.entities.values()
        ],
        "speakers": [
            {"speaker": speaker, "name": named.name, "entity": named.entity}
            for speaker, named in sorted(interview.speakers.items())
        ],
        # What a new entity of each category would be called.
        "pseudonyms": {
            category: groups.new_pseudonym(found, category, language)
            for category in PSEUDONYM_KEYS
            if category != "speaker"
        },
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

