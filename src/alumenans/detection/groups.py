"""The groups an interview names: what the key of the anonymization shows.

A place is a run of words that names something, or a speaker's name, which
is read as if it stood before each of that speaker's turns. A place is
fixed when the person put it in an entity; otherwise it is free: an open
finding, or the name of a speaker that no entity holds yet.

A group is how places are shown together: an entity's places plus the free
places that read like them, or free places alone. Fixed places stay where
the person put them. Free places are grouped by how they read, around the
fixed ones, each time anew: groups are computed when they are shown and
never stored. So is the pseudonym of a group for which the person typed
none.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from alumenans.detection.findings import Evidence
from alumenans.document import interview as actions
from alumenans.document.interview import PERSON, Entity, EntityId, Interview, Masked
from alumenans.document.transcript import Span, span_words
from alumenans.entities import Reading, alike, group_mentions, read
from alumenans.languages import Language
from alumenans.lexicon import base_forms

# The source of the evidence that stands for words marked by hand.
HAND = "hand"


@dataclass(frozen=True, slots=True)
class Place:
    # The words; None for a speaker's name.
    span: Span | None
    # The speaker whose name it is; None for words of the text.
    speaker: int | None
    text: str
    # Whether the person put it in the entity of its group.
    fixed: bool


@dataclass(frozen=True, slots=True)
class Group:
    # None for a group nobody saved: all its places are free.
    entity: Entity | None
    category: str
    # In the order of the text.
    places: tuple[Place, ...]
    # What its places are replaced by if it is masked: the pseudonym the
    # person typed, or the one worked out for it.
    pseudonym: str

    @property
    def masked(self) -> bool:
        return self.entity is not None and isinstance(self.entity.decision, Masked)


def groups(interview: Interview, open: Iterable[Evidence], language: Language) -> list[Group]:
    """The groups of the interview, given the findings the person has not
    decided on, in the order in which they are first named in the text.

    A free place goes to the entity that has a place it reads alike with:
    the nearest such place before it in the text, else the first after it.
    Entities it was moved out of are left out. The free places that fit no
    entity are grouped among themselves."""

    places = _places(interview, open, language)
    gathered: dict[EntityId, list[_Read]] = {entity: [] for entity in interview.entities}
    loose = []
    for place in places:
        home = place.entity if place.entity is not None else _home(place, places, interview)
        if home is None:
            loose.append(place)
        else:
            gathered[home].append(place)
    found = [(interview.entities[entity], members) for entity, members in gathered.items()]
    among_themselves = group_mentions(
        [
            {"id": index, "cat": _base(place.category), "text": place.place.text}
            for index, place in enumerate(loose)
        ],
        lambda word: base_forms(word, language),
    )
    found += [(None, [loose[index] for index in sorted(group.mentions)]) for group in among_themselves]
    found.sort(key=lambda group: group[1][0].at)
    return [
        Group(
            entity,
            entity.category if entity else members[0].category,
            tuple(member.place for member in members),
            pseudonym,
        )
        for (entity, members), pseudonym in zip(found, _pseudonyms(found, language))
    ]


def masks(groups: Iterable[Group]) -> dict[EntityId, str]:
    """For each entity that is masked, the pseudonym in its base form."""

    return {group.entity.id: group.pseudonym for group in groups if group.masked}


def new_pseudonym(groups: Iterable[Group], category: str, language: Language) -> str:
    """What one more group of this category, named after all these, would
    be masked under."""

    return _worked_out(category, {group.pseudonym for group in groups}, language)


def mark(interview: Interview, span: Span, category: str, language: Language) -> Interview:
    """The person points at words the program did not find. No detector
    found the place, so it cannot be free: it is fixed in the entity of
    this category that it reads alike with, else in a new one, which is
    masked. So is every other place where the same words stand."""

    places = _places(interview, [Evidence(span, category, HAND)], language)
    marked = next(place for place in places if place.entity is None and place.place.span == span)
    return actions.mark(interview, span, category, _home(marked, places, interview))


# ---------------------------------------------------------------------------
# Reading the places
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Read:
    """A place as the grouping reads it."""

    place: Place
    category: str
    # The entity it is fixed in, or the entities it was moved out of.
    entity: EntityId | None
    apart: frozenset[EntityId]
    # Where it stands: the index of its turn, and of its first word there.
    # A speaker's name stands before the first word of their first turn.
    at: tuple[int, int]
    reading: Reading


def _places(interview: Interview, open: Iterable[Evidence], language: Language) -> list[_Read]:
    """Every place, fixed and free, in the order of the text."""

    transcript = interview.transcript

    def where(span: Span) -> tuple[int, int, int]:
        turn, first = transcript.positions[span[0]]
        return turn, first, transcript.positions[span[1]][1]

    def as_read(place: Place, category: str, at, entity=None, apart=frozenset()) -> _Read:
        reading = read(place.text, lambda word: base_forms(word, language))
        return _Read(place, category, entity, apart, at, reading)

    def words(span: Span, category: str, entity=None, apart=frozenset()) -> _Read:
        text = " ".join(word.text for word in span_words(transcript, span))
        place = Place(span, None, text, entity is not None)
        return as_read(place, category, where(span)[:2], entity, apart)

    places = [
        words(mention.span, interview.entities[mention.entity].category, mention.entity)
        for mention in interview.mentions
    ]
    moved_out = [(where(apart.span), apart.entity) for apart in interview.aparts]
    for finding in open:
        turn, first, last = where(finding.span)
        apart = frozenset(
            entity
            for (other, low, high), entity in moved_out
            if other == turn and low <= last and first <= high
        )
        places.append(words(finding.span, finding.category, apart=apart))
    first_turn: dict[int, int] = {}
    for index, turn in enumerate(transcript.turns):
        first_turn.setdefault(turn.speaker, index)
    for speaker, named in interview.speakers.items():
        category = interview.entities[named.entity].category if named.entity else PERSON
        place = Place(None, speaker, named.name, named.entity is not None)
        at = (first_turn.get(speaker, -1), -1)
        places.append(as_read(place, category, at, named.entity, named.apart))
    return sorted(places, key=lambda place: (place.at, place.entity is None))


def _home(place: _Read, places: list[_Read], interview: Interview) -> EntityId | None:
    """The entity a free place shows in; None if it reads like no place of
    an entity it may be in."""

    kind = _base(place.category)
    fits = [
        other
        for other in places
        if other.entity is not None
        and other.entity not in place.apart
        and _base(interview.entities[other.entity].category) == kind
        and alike(place.reading, other.reading, kind)
    ]
    before = [other for other in fits if other.at <= place.at]
    nearest = before[-1] if before else fits[0] if fits else None
    return nearest and nearest.entity


def _base(category: str) -> str:
    """The category without its kind: "place:city" is a "place"."""

    return category.split(":")[0]


# ---------------------------------------------------------------------------
# Pseudonyms
# ---------------------------------------------------------------------------


def _pseudonyms(groups: list[tuple[Entity | None, list[_Read]]], language: Language) -> list[str]:
    """The pseudonym of each group. One the person typed is kept. The
    others are the category's label and a number, counted through the
    groups in the order of the text, the free ones included: what a group
    nobody saved shows as proposed is what masking gives it. A group left
    visible takes no number; it is told last what masking would give it."""

    def typed(entity: Entity | None) -> str | None:
        return entity.decision.pseudonym if entity and isinstance(entity.decision, Masked) else None

    def visible(entity: Entity | None) -> bool:
        return entity is not None and not isinstance(entity.decision, Masked)

    taken = {typed(entity) for entity, _ in groups}
    pseudonyms: dict[int, str] = {}
    for last in (False, True):
        for index, (entity, members) in enumerate(groups):
            if visible(entity) == last:
                category = entity.category if entity else members[0].category
                pseudonyms[index] = typed(entity) or _worked_out(category, taken, language)
    return [pseudonyms[index] for index in range(len(groups))]


def _worked_out(category: str, taken: set[str | None], language: Language) -> str:
    """The category's label with the first number that no pseudonym in
    `taken` has, where it is then put; a label in brackets as it is."""

    label = language.default_pseudonyms.get(category) or language.default_pseudonyms["other"]
    if label.startswith("["):
        return label
    number = 1
    while f"{label} {number}" in taken:
        number += 1
    taken.add(f"{label} {number}")
    return f"{label} {number}"
