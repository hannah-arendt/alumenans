"""The interview: the transcript and everything a person decided about it.

One immutable value. Besides the transcript it holds:

* mentions: these words name this entity (a person, an organization, a
  place). The entity carries the category and the pseudonym its mentions are
  replaced by; an entity without a pseudonym is left visible.
* dismissals: the program pointed at these words (a proofreading flag, a
  piece of personal data) and the person said no.
* topic marks on turns, and the real names of the speakers, each of which
  is an entity too: what stands in front of a speaker's turns follows from
  what was decided for that entity.

What the program finds is not here. Findings are computed from the
transcript and laid over these decisions.

Every function returns a new interview and leaves the old one as it was. One
that changes nothing returns the same interview, with the same revision.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Iterable, Sequence

from alumenans.document import editing
from alumenans.document.editing import Edit, EditError, follow_span
from alumenans.document.transcript import (
    InvalidTranscript,
    Span,
    Transcript,
    TurnId,
    same_wording,
    span_words,
)
from alumenans.document.transcript import validate as validate_transcript
from alumenans.text import letters

EntityId = int

# What a dismissal is a "no" to: a proofreading flag, or a finding of
# personal data.
PROOFREADING = "proofreading"
PERSONAL_DATA = "personal_data"
# The category of a speaker's entity.
PERSON = "person"


@dataclass(frozen=True, slots=True)
class Mention:
    """These words name this entity. The words lie inside one turn."""

    span: Span
    entity: EntityId


@dataclass(frozen=True, slots=True)
class Dismissal:
    """The program pointed at these words and the person said no."""

    span: Span
    # PROOFREADING or PERSONAL_DATA.
    of: str


@dataclass(frozen=True, slots=True)
class Entity:
    id: EntityId
    category: str
    # In its base form. None: the entity's mentions are left visible.
    pseudonym: str | None


@dataclass(frozen=True, slots=True)
class SpeakerName:
    """A speaker's real name, as the person typed it, and the entity it
    names."""

    name: str
    entity: EntityId


@dataclass(frozen=True)
class Interview:
    """Mentions do not overlap each other, so a mention is named by its
    span. An entity exists exactly as long as it has a mention or is a
    speaker."""

    transcript: Transcript = Transcript()
    mentions: frozenset[Mention] = frozenset()
    dismissals: frozenset[Dismissal] = frozenset()
    entities: dict[EntityId, Entity] = field(default_factory=dict)
    # The title of the topic that starts at a turn; may be empty.
    topics: dict[TurnId, str] = field(default_factory=dict)
    speakers: dict[int, SpeakerName] = field(default_factory=dict)
    revision: int = 0
    next_entity_id: EntityId = 1


# ---------------------------------------------------------------------------
# Editing the text
# ---------------------------------------------------------------------------


def edit(interview: Interview, change: Edit) -> Interview:
    """Applies one edit to the transcript; the decisions follow."""

    return follow(interview, *editing.apply(interview.transcript, change))


def retext(interview: Interview, turn_id: TurnId, text: str) -> Interview:
    """Makes a turn read `text`; the decisions follow."""

    return follow(interview, *editing.retext(interview.transcript, turn_id, text))


def follow(interview: Interview, transcript: Transcript, mapping: editing.Mapping) -> Interview:
    """The interview after its transcript was edited into `transcript`.

    A mention or a dismissal moves with its words. It goes when all of them
    are deleted. A turn split inside it cuts it in two. A dismissal also
    goes when its words were reworded: it was about the old wording. A
    mention stays, because a corrected name still names the same person.

    Topic marks go with their turns."""

    old = interview.transcript
    if transcript is old:
        return interview
    mentions = [
        Mention(piece, mention.entity)
        for mention in interview.mentions
        for piece in follow_span(old, transcript, mapping, mention.span)
    ]
    dismissals = set()
    for dismissal in interview.dismissals:
        pieces = follow_span(old, transcript, mapping, dismissal.span)
        now = [word for piece in pieces for word in span_words(transcript, piece)]
        if _heard(now) == _heard(span_words(old, dismissal.span)):
            dismissals.update(Dismissal(piece, dismissal.of) for piece in pieces)
    return _changed(
        interview,
        transcript=transcript,
        mentions=_apart(transcript, mentions),
        dismissals=frozenset(dismissals),
        topics={
            turn: title
            for turn, title in interview.topics.items()
            if turn in transcript.turn_indexes
        },
    )


def _heard(words) -> list[str]:
    """The letters of each word; a word without any, a dash say, is left
    out. Two runs of words with the same result read the same aloud."""

    return [heard for word in words if (heard := letters(word.text))]


def _apart(transcript: Transcript, mentions: Iterable[Mention]) -> frozenset[Mention]:
    """The mentions with overlaps removed: a mention gives up the words that
    a mention starting before it already covers.

    When n words become m others, every span that held one of the old words
    grows to hold all the new ones, so two mentions that were side by side
    can come out of an edit overlapping. Every word that was covered stays
    covered."""

    kept = []
    free = (-1, 0)  # the turn of the mention before, and the first word after it
    placed = [(*_place(transcript, mention.span), mention.entity) for mention in mentions]
    for turn, first, last, entity in sorted(placed):
        if turn == free[0]:
            first = max(first, free[1])
        if first > last:
            continue
        words = transcript.turns[turn].words
        kept.append(Mention((words[first].id, words[last].id), entity))
        free = (turn, last + 1)
    return frozenset(kept)


# ---------------------------------------------------------------------------
# Anonymization
# ---------------------------------------------------------------------------


def add_entity(
    interview: Interview, spans: Iterable[Span], category: str, pseudonym: str | None
) -> Interview:
    """A new entity, named by the words of each span. Its identifier is the
    interview's `next_entity_id` before the call."""

    entity = Entity(interview.next_entity_id, category, _pseudonym(pseudonym))
    return _mention(interview, spans, entity)


def add_mentions(interview: Interview, spans: Iterable[Span], entity: EntityId) -> Interview:
    """The words of each span name an entity that already exists."""

    return _mention(interview, spans, _entity(interview, entity))


def _mention(interview: Interview, spans: Iterable[Span], entity: Entity) -> Interview:
    """A mention laid over other mentions replaces them: the person chose a
    longer name, or another entity. It also takes back a "not personal
    data" said about any of its words."""

    transcript = interview.transcript
    places = [_place(transcript, span) for span in spans]
    if not places:
        raise EditError("an entity needs a mention")
    if any(_overlap(a, b) for index, a in enumerate(places) for b in places[:index]):
        raise EditError("the new mentions overlap", reason="edit.mentions_overlap")

    def clear(span: Span) -> bool:
        place = _place(transcript, span)
        return not any(_overlap(place, taken) for taken in places)

    return _changed(
        interview,
        entities={**interview.entities, entity.id: entity},
        next_entity_id=max(interview.next_entity_id, entity.id + 1),
        mentions=frozenset(
            [mention for mention in interview.mentions if clear(mention.span)]
            + [Mention(_span(transcript, place), entity.id) for place in places]
        ),
        dismissals=frozenset(
            dismissal
            for dismissal in interview.dismissals
            if dismissal.of != PERSONAL_DATA or clear(dismissal.span)
        ),
    )


def mark(interview: Interview, span: Span, category: str, pseudonym: str | None) -> Interview:
    """The person points at words the program did not find: a new entity,
    mentioned there and at every other place where the same words stand and
    nothing is mentioned yet. The person should not have to hunt for the
    other places."""

    transcript = interview.transcript
    chosen = _place(transcript, span)
    mentioned = [_place(transcript, mention.span) for mention in interview.mentions]
    spans = [span]
    for other in same_wording(transcript, span):
        place = _place(transcript, other)
        if not _overlap(place, chosen) and not any(_overlap(place, taken) for taken in mentioned):
            spans.append(other)
    return add_entity(interview, spans, category, pseudonym)


def remove_mention(interview: Interview, span: Span) -> Interview:
    """These words name nothing after all."""

    found = [mention for mention in interview.mentions if mention.span == span]
    if not found:
        raise EditError(f"no mention on words {span[0]}..{span[1]}")
    return _changed(interview, mentions=interview.mentions - set(found))


def join_entities(interview: Interview, entity: EntityId, into: EntityId) -> Interview:
    """Two entities are one: the mentions of `entity` become mentions of
    `into`, which keeps its category and pseudonym. So does a speaker."""

    _entity(interview, entity)
    _entity(interview, into)
    return _changed(
        interview,
        mentions=frozenset(
            Mention(mention.span, into) if mention.entity == entity else mention
            for mention in interview.mentions
        ),
        speakers={
            speaker: replace(named, entity=into) if named.entity == entity else named
            for speaker, named in interview.speakers.items()
        },
    )


def set_category(interview: Interview, entity: EntityId, category: str) -> Interview:
    changed = replace(_entity(interview, entity), category=category)
    return _changed(interview, entities={**interview.entities, entity: changed})


def set_pseudonym(interview: Interview, entity: EntityId, pseudonym: str | None) -> Interview:
    """None or blank: the entity is left visible."""

    changed = replace(_entity(interview, entity), pseudonym=_pseudonym(pseudonym))
    return _changed(interview, entities={**interview.entities, entity: changed})


def _entity(interview: Interview, entity: EntityId) -> Entity:
    if entity not in interview.entities:
        raise EditError(f"no entity {entity}")
    return interview.entities[entity]


def _pseudonym(text: str | None) -> str | None:
    return " ".join((text or "").split()) or None


# ---------------------------------------------------------------------------
# Speakers, dismissals, topic marks
# ---------------------------------------------------------------------------


def name_speaker(interview: Interview, speaker: int, name: str, pseudonym: str | None) -> Interview:
    """Gives a speaker their real name. The first time, the name becomes a
    new entity, a person with this pseudonym; after that the entity stays,
    whatever the name is changed to. A blank name takes it back."""

    name = " ".join(name.split())
    speakers = dict(interview.speakers)
    entities = interview.entities
    next_entity_id = interview.next_entity_id
    if not name:
        speakers.pop(speaker, None)
    elif speaker in speakers:
        speakers[speaker] = replace(speakers[speaker], name=name)
    else:
        entity = Entity(next_entity_id, PERSON, _pseudonym(pseudonym))
        entities = {**entities, entity.id: entity}
        next_entity_id += 1
        speakers[speaker] = SpeakerName(name, entity.id)
    return _changed(interview, speakers=speakers, entities=entities, next_entity_id=next_entity_id)


def dismiss(interview: Interview, spans: Sequence[Span], of: str) -> Interview:
    """The person's "no" to what the program said about each span."""

    for span in spans:
        _place(interview.transcript, span)
    added = {Dismissal(span, of) for span in spans}
    return _changed(interview, dismissals=interview.dismissals | added)


def set_topic(interview: Interview, turn_id: TurnId, title: str) -> Interview:
    """A topic starts at this turn."""

    if turn_id not in interview.transcript.turn_indexes:
        raise EditError(f"no turn {turn_id}")
    return _changed(interview, topics={**interview.topics, turn_id: title.strip()})


def remove_topic(interview: Interview, turn_id: TurnId) -> Interview:
    return _changed(
        interview,
        topics={turn: title for turn, title in interview.topics.items() if turn != turn_id},
    )


# ---------------------------------------------------------------------------
# Shared
# ---------------------------------------------------------------------------


def _changed(interview: Interview, **fields) -> Interview:
    """The interview with these fields, as the next revision. Entities left
    without a mention and without a speaker are removed."""

    after = replace(interview, **fields)
    named = _named(after)
    if named != after.entities.keys():
        entities = {key: entity for key, entity in after.entities.items() if key in named}
        after = replace(after, entities=entities)
    if after == interview:
        return interview
    return replace(after, revision=interview.revision + 1)


def _named(interview: Interview) -> set[EntityId]:
    """The entities that something refers to."""

    return {mention.entity for mention in interview.mentions} | {
        named.entity for named in interview.speakers.values()
    }


def _place(transcript: Transcript, span: Span) -> tuple[int, int, int]:
    """Where a span is: the index of its turn, and of its first and last
    word there."""

    first = transcript.positions.get(span[0])
    last = transcript.positions.get(span[1])
    if first is None or last is None or first[0] != last[0] or last[1] < first[1]:
        raise EditError(f"words {span[0]}..{span[1]} are not a run inside one turn", reason="edit.across_turns")
    return first[0], first[1], last[1]


def _span(transcript: Transcript, place: tuple[int, int, int]) -> Span:
    words = transcript.turns[place[0]].words
    return words[place[1]].id, words[place[2]].id


def _overlap(one: tuple[int, int, int], other: tuple[int, int, int]) -> bool:
    return one[0] == other[0] and one[1] <= other[2] and other[1] <= one[2]


class InvalidInterview(InvalidTranscript):
    """An interview breaks one of the rules it is built on. Always a bug."""


def validate(interview: Interview) -> None:
    """Raises InvalidInterview, or InvalidTranscript for the transcript,
    unless every rule of the structure holds."""

    transcript = interview.transcript
    validate_transcript(transcript)
    try:
        mentions = sorted(_place(transcript, mention.span) for mention in interview.mentions)
        for dismissal in interview.dismissals:
            _place(transcript, dismissal.span)
    except EditError as error:
        raise InvalidInterview(str(error)) from None
    for one, other in zip(mentions, mentions[1:]):
        if _overlap(one, other):
            raise InvalidInterview(f"two mentions overlap in turn {transcript.turns[one[0]].id}")
    for key, entity in interview.entities.items():
        if entity.id != key or not 0 < key < interview.next_entity_id:
            raise InvalidInterview(f"entity {key} was not issued by this interview")
    if _named(interview) != interview.entities.keys():
        raise InvalidInterview("the entities are not exactly those that are mentioned")
    for turn in interview.topics:
        if turn not in transcript.turn_indexes:
            raise InvalidInterview(f"a topic is marked on turn {turn}, which does not exist")
