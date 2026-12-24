"""The interview: the transcript and everything a person decided about it.

One immutable value. Besides the transcript it holds:

* mentions: these words name this entity (a person, an organization, a
  place). The entity carries the category, the decision about its mentions
  (masked under a pseudonym, or left visible) and the name the person gave
  it, if any.
* what is apart: these words do not name that entity, though they read as
  if they did.
* dismissals: the program pointed at these words (a proofreading flag, a
  piece of personal data) and the person said no.
* topic marks on turns, and the real names of the speakers. A speaker's
  name is text like the words of a turn: it names an entity once the
  person says so, and what stands in front of the speaker's turns follows
  from what was decided for that entity.

Only what the person said is here. What the program finds, and how it
groups what nobody decided on, is computed from the transcript and laid
over these decisions (`alumenans.detection`).

Every function returns a new interview and leaves the old one as it was. One
that changes nothing returns the same interview, with the same revision.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Iterable, Sequence

from alumenans.document import editing
from alumenans.document.editing import EditError, Replaced, follow_span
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

# The category of a speaker's entity.
PERSON = "person"


class Hint(Enum):
    """What the program points at in the text: a proofreading flag, or a
    finding of personal data."""

    PROOFREADING = "proofreading"
    PERSONAL_DATA = "personal_data"


@dataclass(frozen=True, slots=True)
class Mention:
    """These words name this entity. The words lie inside one turn."""

    span: Span
    entity: EntityId


@dataclass(frozen=True, slots=True)
class Dismissal:
    """The program pointed at these words and the person said no."""

    span: Span
    of: Hint


@dataclass(frozen=True, slots=True)
class Apart:
    """These words do not name this entity: the person moved them out of
    it. The grouping keeps them out of it from then on."""

    span: Span
    entity: EntityId


@dataclass(frozen=True, slots=True)
class Masked:
    """The entity's mentions are replaced by a pseudonym."""

    # The one the person typed, in its base form. None: the one that is
    # worked out for the entity, from its category and its place in the
    # text.
    pseudonym: str | None = None


@dataclass(frozen=True, slots=True)
class Visible:
    """The entity's mentions are left as they are."""


Decision = Masked | Visible


@dataclass(frozen=True, slots=True)
class Entity:
    id: EntityId
    category: str
    decision: Decision = Masked()
    # What the person calls it; None: it is called by one of its wordings.
    name: str | None = None


@dataclass(frozen=True, slots=True)
class SpeakerName:
    """A speaker's real name, as the person typed it; the entity it names,
    once the person has said which; and the entities the person moved it
    out of."""

    name: str
    entity: EntityId | None = None
    apart: frozenset[EntityId] = frozenset()


@dataclass(frozen=True)
class Interview:
    """Mentions do not overlap each other, so a mention is named by its
    span. An entity exists exactly as long as it has a mention or is a
    speaker, and what is apart from it goes with it. Nothing is both a
    mention of an entity and apart from it."""

    transcript: Transcript = Transcript()
    mentions: frozenset[Mention] = frozenset()
    aparts: frozenset[Apart] = frozenset()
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


def retext(interview: Interview, turn_id: TurnId, text: str) -> Interview:
    """Makes a turn read `text`; the decisions follow."""

    return follow(interview, *editing.retext(interview.transcript, turn_id, text))


def replace_spans(interview: Interview, replacements: Sequence[tuple[Span, str]]) -> Interview:
    """Puts new text in place of the words of each span, one span after
    another; the decisions follow. Each span lies inside one turn.

    Text that is only punctuation, a comma say, is not a word by itself:
    it is attached to the word in front of the span. At the start of a
    turn there is no such word, and the punctuation is dropped."""

    for span, text in replacements:
        index, first, last = _place(interview.transcript, span)
        turn = interview.transcript.turns[index]
        count = last - first + 1
        texts = text.split()
        if texts and not any(letters(word) for word in texts):
            if first == 0:
                texts = []
            else:
                first -= 1
                count += 1
                texts = [turn.words[first].text + "".join(texts)]
        interview = follow(interview, *editing.replace_words(interview.transcript, turn.id, first, count, texts))
    return interview


def split_at(interview: Interview, turn_id: TurnId, before: str, after: str) -> Interview:
    """Makes a turn read `before` followed by `after`, and cuts it in
    two between them; the decisions follow. The cut may be inside what
    was one word, and the two texts may differ from what the turn read."""

    interview = retext(interview, turn_id, f"{before} {after}")
    return follow(interview, *editing.split_turn(interview.transcript, turn_id, len(before.split())))


def merge_into_previous(interview: Interview, turn_id: TurnId) -> Interview:
    """Joins a turn to the one before it, which must be by the same
    speaker; the decisions follow."""

    index = interview.transcript.turn_indexes.get(turn_id)
    if not index:
        raise EditError(f"no turn before turn {turn_id}")
    previous = interview.transcript.turns[index - 1]
    return follow(interview, *editing.merge_turns(interview.transcript, previous.id))


def set_speaker(interview: Interview, turn_id: TurnId, speaker: int) -> Interview:
    """Assigns a whole turn to `speaker`; the decisions stay where they
    are."""

    return follow(interview, *editing.set_speaker(interview.transcript, turn_id, speaker))


def follow(interview: Interview, transcript: Transcript, replaced: Replaced) -> Interview:
    """The interview after its transcript was edited into `transcript`.

    A mention, a dismissal or what is apart moves with its words. It goes
    when all of them are deleted. A turn split inside it cuts it in two. A
    dismissal also goes when its words were reworded: it was about the old
    wording. A mention stays, because a corrected name still names the same
    person.

    Topic marks go with their turns."""

    old = interview.transcript
    if transcript is old:
        return interview
    mentions = [
        Mention(piece, mention.entity)
        for mention in interview.mentions
        for piece in follow_span(old, transcript, replaced, mention.span)
    ]
    dismissals = set()
    for dismissal in interview.dismissals:
        pieces = follow_span(old, transcript, replaced, dismissal.span)
        now = [word for piece in pieces for word in span_words(transcript, piece)]
        if _heard(now) == _heard(span_words(old, dismissal.span)):
            dismissals.update(Dismissal(piece, dismissal.of) for piece in pieces)
    return _changed(
        interview,
        transcript=transcript,
        mentions=_side_by_side(transcript, mentions),
        aparts=frozenset(
            Apart(piece, apart.entity)
            for apart in interview.aparts
            for piece in follow_span(old, transcript, replaced, apart.span)
        ),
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


def _side_by_side(transcript: Transcript, mentions: Iterable[Mention]) -> frozenset[Mention]:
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
    interview: Interview,
    spans: Iterable[Span],
    category: str,
    decision: Decision = Masked(),
    speakers: Iterable[int] = (),
) -> Interview:
    """A new entity, named by the words of each span and by the names of
    these speakers. Its identifier is the interview's `next_entity_id`
    before the call."""

    entity = Entity(interview.next_entity_id, category, _decision(decision))
    return _name(interview, spans, speakers, entity)


def add_mentions(
    interview: Interview, spans: Iterable[Span], entity: EntityId, speakers: Iterable[int] = ()
) -> Interview:
    """The words of each span, and the names of these speakers, name an
    entity that already exists. Said of what was moved out of that entity,
    it takes the moving out back."""

    return _name(interview, spans, speakers, _entity(interview, entity))


def _name(
    interview: Interview, spans: Iterable[Span], speakers: Iterable[int], entity: Entity
) -> Interview:
    """A mention laid over other mentions replaces them: the person chose a
    longer name, or another entity. It also takes back a "not personal
    data" said about any of its words."""

    transcript = interview.transcript
    places = [_place(transcript, span) for span in spans]
    speakers = set(speakers)
    if not places and not speakers:
        raise EditError("an entity needs a mention")
    if speakers - interview.speakers.keys():
        raise EditError("a speaker without a name names nothing")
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
            if dismissal.of != Hint.PERSONAL_DATA or clear(dismissal.span)
        ),
        speakers={
            speaker: replace(named, entity=entity.id) if speaker in speakers else named
            for speaker, named in interview.speakers.items()
        },
    )


def mark(
    interview: Interview, span: Span, category: str, entity: EntityId | None = None
) -> Interview:
    """The person points at words the program did not find: they name
    `entity` or, without one, a new entity that is masked. So does every
    other place where the same words stand and nothing is mentioned yet:
    the person should not have to hunt for the other places."""

    transcript = interview.transcript
    chosen = _place(transcript, span)
    mentioned = [_place(transcript, mention.span) for mention in interview.mentions]
    spans = [span]
    for other in same_wording(transcript, span):
        place = _place(transcript, other)
        if not _overlap(place, chosen) and not any(_overlap(place, taken) for taken in mentioned):
            spans.append(other)
    if entity is None:
        return add_entity(interview, spans, category)
    return add_mentions(interview, spans, entity)


def remove_mention(interview: Interview, span: Span) -> Interview:
    """These words name nothing after all."""

    return _changed(interview, mentions=interview.mentions - {_mention(interview, span)})


def keep_apart(
    interview: Interview, entity: EntityId, spans: Iterable[Span] = (), speakers: Iterable[int] = ()
) -> Interview:
    """The words of each span, and the names of these speakers, are not of
    this entity, whether they named it or only read as if they did. A
    mention of it on those words goes, and a speaker's name names it no
    longer."""

    _entity(interview, entity)
    spans = list(spans)
    for span in spans:
        _place(interview.transcript, span)
    named = dict(interview.speakers)
    for speaker in speakers:
        if speaker not in named:
            raise EditError(f"speaker {speaker} has no name")
        name = named[speaker]
        named[speaker] = replace(
            name, entity=None if name.entity == entity else name.entity, apart=name.apart | {entity}
        )
    return _changed(
        interview,
        mentions=interview.mentions - {Mention(span, entity) for span in spans},
        aparts=interview.aparts | {Apart(span, entity) for span in spans},
        speakers=named,
    )


def _mention(interview: Interview, span: Span) -> Mention:
    for mention in interview.mentions:
        if mention.span == span:
            return mention
    raise EditError(f"no mention on words {span[0]}..{span[1]}")


def join_entities(interview: Interview, entity: EntityId, into: EntityId) -> Interview:
    """Two entities are one: the mentions of `entity` become mentions of
    `into`, which keeps its category and decision, and its name if it has
    one. So does a speaker. What was apart from `entity` is apart from
    `into`, except the mentions of the two: the person has just said that
    those belong together."""

    gone = _entity(interview, entity)
    kept = _entity(interview, into)

    def one(other: EntityId) -> EntityId:
        return into if other == entity else other

    return _changed(
        interview,
        entities={**interview.entities, into: replace(kept, name=kept.name or gone.name)},
        mentions=frozenset(Mention(mention.span, one(mention.entity)) for mention in interview.mentions),
        aparts=frozenset(Apart(apart.span, one(apart.entity)) for apart in interview.aparts),
        speakers={
            speaker: replace(
                named,
                entity=named.entity and one(named.entity),
                apart=frozenset(map(one, named.apart)),
            )
            for speaker, named in interview.speakers.items()
        },
    )


def set_category(interview: Interview, entity: EntityId, category: str) -> Interview:
    changed = replace(_entity(interview, entity), category=category)
    return _changed(interview, entities={**interview.entities, entity: changed})


def set_decision(interview: Interview, entity: EntityId, decision: Decision) -> Interview:
    changed = replace(_entity(interview, entity), decision=_decision(decision))
    return _changed(interview, entities={**interview.entities, entity: changed})


def rename(interview: Interview, entity: EntityId, name: str | None) -> Interview:
    """What the person calls the entity. None or blank: it is called by one
    of its wordings again."""

    changed = replace(_entity(interview, entity), name=_spaced(name))
    return _changed(interview, entities={**interview.entities, entity: changed})


def _entity(interview: Interview, entity: EntityId) -> Entity:
    if entity not in interview.entities:
        raise EditError(f"no entity {entity}")
    return interview.entities[entity]


def _decision(decision: Decision) -> Decision:
    if isinstance(decision, Masked):
        return Masked(_spaced(decision.pseudonym))
    return decision


def _spaced(text: str | None) -> str | None:
    """The text with single spaces between its words; None if it has none."""

    return " ".join((text or "").split()) or None


# ---------------------------------------------------------------------------
# Speakers, dismissals, topic marks
# ---------------------------------------------------------------------------


def name_speaker(interview: Interview, speaker: int, name: str) -> Interview:
    """Gives a speaker their real name. The name names no entity until the
    person says which; once it does, the entity stays, whatever the name is
    changed to. A blank name takes it back."""

    speakers = dict(interview.speakers)
    name = _spaced(name)
    if name is None:
        speakers.pop(speaker, None)
    else:
        speakers[speaker] = replace(speakers.get(speaker) or SpeakerName(name), name=name)
    return _changed(interview, speakers=speakers)


def dismiss(interview: Interview, spans: Sequence[Span], of: Hint) -> Interview:
    """The person's "no" to what the program said about each span. Words
    that are not personal data name nothing: a mention of exactly those
    words goes. One that only shares words with them stays: the "no" was to
    another wording."""

    for span in spans:
        _place(interview.transcript, span)
    mentions = interview.mentions
    if of == Hint.PERSONAL_DATA:
        mentions = frozenset(mention for mention in mentions if mention.span not in spans)
    added = {Dismissal(span, of) for span in spans}
    return _changed(interview, mentions=mentions, dismissals=interview.dismissals | added)


def restore(interview: Interview, spans: Iterable[Span]) -> Interview:
    """Takes back the "not personal data" said about each span."""

    taken = {Dismissal(span, Hint.PERSONAL_DATA) for span in spans}
    return _changed(interview, dismissals=interview.dismissals - taken)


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
    without a mention and without a speaker are removed, and with them what
    was apart from them. What the person said last wins: a mention of an
    entity takes back that words it covers were apart from it. Words that
    reach beyond the mention stay apart: they are another wording."""

    after = replace(interview, **fields)
    transcript = after.transcript
    named = _named(after)
    mentioned: dict[EntityId, list[tuple[int, int, int]]] = {}
    if after.aparts:
        for mention in after.mentions:
            mentioned.setdefault(mention.entity, []).append(_place(transcript, mention.span))
    after = replace(
        after,
        entities={key: entity for key, entity in after.entities.items() if key in named},
        aparts=frozenset(
            apart
            for apart in after.aparts
            if apart.entity in named
            and not any(
                _within(_place(transcript, apart.span), place)
                for place in mentioned.get(apart.entity, ())
            )
        ),
        speakers={
            speaker: replace(name, apart=frozenset(name.apart & named - {name.entity}))
            for speaker, name in after.speakers.items()
        },
    )
    if after == interview:
        return interview
    return replace(after, revision=interview.revision + 1)


def _named(interview: Interview) -> set[EntityId]:
    """The entities that something refers to."""

    return {mention.entity for mention in interview.mentions} | {
        named.entity for named in interview.speakers.values() if named.entity is not None
    }


def _place(transcript: Transcript, span: Span) -> tuple[int, int, int]:
    """Returns where a span is: the index of its turn, and the indexes of
    its first word and of its last word in that turn. Raises `EditError`
    if the span is not a run of words inside one turn."""

    try:
        return transcript.locate(span)
    except LookupError as error:
        raise EditError(str(error), reason="edit.across_turns") from None


def _span(transcript: Transcript, place: tuple[int, int, int]) -> Span:
    words = transcript.turns[place[0]].words
    return words[place[1]].id, words[place[2]].id


def _within(one: tuple[int, int, int], other: tuple[int, int, int]) -> bool:
    """Whether every word of one place is a word of the other."""

    return one[0] == other[0] and other[1] <= one[1] and one[2] <= other[2]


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
        for marked in interview.dismissals | interview.aparts:
            _place(transcript, marked.span)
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
    apart = {(apart.span, apart.entity) for apart in interview.aparts} | {
        (speaker, entity) for speaker, named in interview.speakers.items() for entity in named.apart
    }
    if not {entity for _, entity in apart} <= interview.entities.keys():
        raise InvalidInterview("something is apart from an entity that does not exist")
    of = {(mention.span, mention.entity) for mention in interview.mentions} | {
        (speaker, named.entity) for speaker, named in interview.speakers.items()
    }
    if apart & of:
        raise InvalidInterview("a mention of an entity is apart from it")
    for turn in interview.topics:
        if turn not in transcript.turn_indexes:
            raise InvalidInterview(f"a topic is marked on turn {turn}, which does not exist")
