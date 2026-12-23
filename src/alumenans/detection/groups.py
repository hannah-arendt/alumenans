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

Two places read alike when they are forms of one wording ("Zemfira" in two
cases: word by word, some base form in common, the question proofreading
asks of a word), or when one is a single word of the other, a name given in
part. The second sign is the most useful and the most dangerous: with two
Natalyas in a conversation, a lone "Natalya" could be either. It goes with
the one named nearest before it, else the first after it, and the person
moves it if that is wrong.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from alumenans.detection.findings import Evidence, open_findings
from alumenans.document import interview as actions
from alumenans.document.editing import EditError
from alumenans.document.interview import (
    PERSON,
    PERSONAL_DATA,
    Decision,
    Entity,
    EntityId,
    Interview,
    Masked,
    Visible,
)
from alumenans.document.transcript import Span, span_words
from alumenans.languages import Language
from alumenans.lexicon import base_forms
from alumenans.text import WORD, bare, key as word_key

# The source of the evidence that stands for words marked by hand.
HAND = "hand"

# A wording as the grouping reads it: for each of its words, what the base
# form of that word may be.
Reading = tuple[frozenset[str], ...]

# The categories in which a name can be given in part. Ages and dates do not
# come in parts.
IN_PARTS = {"person", "org", "place"}


@dataclass(frozen=True, slots=True)
class Place:
    # The words; None for a speaker's name.
    span: Span | None
    # The speaker whose name it is; None for words of the text.
    speaker: int | None
    text: str
    # Whether the person put it in the entity of its group.
    fixed: bool

    @property
    def key(self) -> str:
        """What the page calls it by: "w3-4" for words, "s2" for the name
        of speaker 2."""

        return f"s{self.speaker}" if self.span is None else f"w{self.span[0]}-{self.span[1]}"


def entity_key(entity: EntityId) -> str:
    """Returns the key of the group of a saved entity: "e5" for entity 5."""

    return f"e{entity}"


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
    # Where it is first named: the index of the turn and of the word there.
    at: tuple[int, int] = (0, 0)

    @property
    def masked(self) -> bool:
        return self.entity is not None and isinstance(self.entity.decision, Masked)

    @property
    def key(self) -> str:
        """What the page calls it by: "e5" for entity 5; a group nobody
        saved is called by its first place."""

        return entity_key(self.entity.id) if self.entity else self.places[0].key

    @property
    def free(self) -> tuple[Place, ...]:
        return tuple(place for place in self.places if not place.fixed)

    @property
    def wordings(self) -> list[str]:
        """How it is called, each wording once, in the order of the text."""

        return list(dict.fromkeys(bare(place.text) for place in self.places))


def groups(interview: Interview, open: Iterable[Evidence], language: Language) -> list[Group]:
    """The groups of the interview, given the findings the person has not
    decided on, in the order in which they are first named in the text.

    A free place goes to the entity that has a place it reads alike with:
    the nearest such place before it in the text, else the first after it.
    Entities it was moved out of are left out. The free places that fit no
    entity are grouped among themselves, by the same rule."""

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
    found += [(None, members) for members in _among_themselves(loose)]
    found.sort(key=lambda group: group[1][0].at)
    return [
        Group(
            entity,
            entity.category if entity else members[0].category,
            tuple(member.place for member in members),
            pseudonym,
            members[0].at,
        )
        for (entity, members), pseudonym in zip(found, _pseudonyms(found, language))
    ]


def masks(groups: Iterable[Group]) -> dict[EntityId, str]:
    """For each entity that is masked, the pseudonym in its base form."""

    return {group.entity.id: group.pseudonym for group in groups if group.masked}


def name(group: Group, language: Language) -> str:
    """What the group is called in the key: the name the person gave it,
    else the longest of its wordings that is in base form, else the longest
    of all. It is chosen from the wordings and never generated: a generated
    base form can be wrong, and a name that stands nowhere in the text
    confuses."""

    if group.entity and group.entity.name:
        return group.entity.name
    wordings = group.wordings
    return max([wording for wording in wordings if _in_base_form(wording, language)] or wordings, key=len)


def _in_base_form(wording: str, language: Language) -> bool:
    """Whether every word of the wording may be its own base form. Without
    a dictionary every word is."""

    if language.dictionary is None:
        return True
    plain = [word_key(bare(word), language) for word in wording.split()]
    return all(
        word in {word_key(form, language) for form in language.dictionary.base_forms(word)}
        for word in plain
    )


# ---------------------------------------------------------------------------
# What a person does to a group
#
# Each gives the interview after it, and the entity the step was about.
# Selecting saves nothing. Any change to a group saves that group, and a
# group saved for the first time is masked. Saving a group fixes the places
# it shows at that moment.
# ---------------------------------------------------------------------------


def mask(
    interview: Interview, findings: list[Evidence], language: Language, key: str, pseudonym: str | None
) -> tuple[Interview, EntityId]:
    """Masks a group, with every place it shows: under the pseudonym the
    person typed, or with none under the one it had. Typing the pseudonym
    that is worked out for the group is typing none."""

    group = _group(interview, findings, language, key)
    typed = " ".join((pseudonym or "").split()) or None
    had = group.entity.decision.pseudonym if group.masked else None
    if typed is None or (typed == group.pseudonym and had is None):
        typed = had
    return _decided(interview, group, Masked(typed))


def leave_visible(
    interview: Interview, findings: list[Evidence], language: Language, key: str
) -> tuple[Interview, EntityId]:
    """Leaves a group visible, with every place it shows."""

    return _decided(interview, _group(interview, findings, language, key), Visible())


def take_in(
    interview: Interview, findings: list[Evidence], language: Language, key: str
) -> tuple[Interview, EntityId]:
    """Fixes the places a group shows in it. A group nobody saved is saved
    by that, and so masked."""

    return _saved(interview, _group(interview, findings, language, key), new=True)


def set_category(
    interview: Interview, findings: list[Evidence], language: Language, key: str, category: str
) -> tuple[Interview, EntityId]:
    interview, entity = _saved(interview, _group(interview, findings, language, key))
    return actions.set_category(interview, entity, category), entity


def join(
    interview: Interview, findings: list[Evidence], language: Language, key: str, into: str
) -> tuple[Interview, EntityId]:
    """Two groups are one. The one joined into keeps its category and its
    decision, and takes every place that either shows."""

    gone = _group(interview, findings, language, key)
    kept = _group(interview, findings, language, into)
    if gone.key == kept.key:
        raise EditError("a group is not joined with itself")
    interview, entity = _saved(interview, kept, new=True)
    if gone.entity:
        interview = actions.join_entities(interview, gone.entity.id, entity)
    return _fixed(interview, gone.places if gone.entity is None else gone.free, entity), entity


def rename(
    interview: Interview, findings: list[Evidence], language: Language, key: str, name: str
) -> tuple[Interview, EntityId]:
    """The person gives a group a name of their own; a blank one gives it
    back the name taken from the text."""

    interview, entity = _saved(interview, _group(interview, findings, language, key))
    return actions.rename(interview, entity, name), entity


def move_out(
    interview: Interview, findings: list[Evidence], language: Language, place: str
) -> tuple[Interview, EntityId]:
    """The person moves a place out of its group. The group it leaves is
    saved, the place is not of it from now on, and it is free again: the
    grouping says where it shows, and nothing is saved there.

    Words that no detector found cannot be free. They are fixed at once in
    the entity they read alike with, else in a new one."""

    group, moved = _place(interview, findings, language, place)
    if len(group.places) < 2:
        raise EditError("the only place of a group is not moved out of it")
    interview, entity = _saved(interview, group)
    # A new place of a saved group was never fixed in it: it is only kept
    # apart from now on.
    if moved.span is None:
        return actions.keep_apart(interview, entity, speakers=[moved.speaker]), entity
    interview = actions.keep_apart(interview, entity, [moved.span])
    transcript = interview.transcript
    found = {word.id for finding in findings for word in span_words(transcript, finding.span)}
    if not any(word.id in found for word in span_words(transcript, moved.span)):
        home = _reads_like(interview, moved.span, group.category, language)
        if home is None:
            interview = actions.add_entity(interview, [moved.span], group.category)
        else:
            interview = actions.add_mentions(interview, [moved.span], home)
    return interview, entity


def move_place(
    interview: Interview, findings: list[Evidence], language: Language, place: str, into: str
) -> tuple[Interview, EntityId]:
    """The person puts a place into a group they name. Both groups are
    saved by it: the one it leaves, if places are left in it, and the one
    it goes to, where it is fixed. The step is about the group it left,
    else about the one it went to."""

    group, moved = _place(interview, findings, language, place)
    target = _group(interview, findings, language, into)
    if group.key == target.key:
        raise EditError("the place is in that group")
    left = None
    if len(group.places) > 1:
        interview, left = _saved(interview, group)
    interview, entity = _saved(interview, target)
    return _fixed(interview, [moved], entity), left or entity


def _place(
    interview: Interview, findings: list[Evidence], language: Language, key: str
) -> tuple[Group, Place]:
    for group in groups(interview, open_findings(interview, findings), language):
        for place in group.places:
            if place.key == key:
                return group, place
    raise EditError(f"no place {key}")


def differing(before: list[Group], after: list[Group]) -> Group | None:
    """The first group of `after`, in the order of the text, that `before`
    did not have as it is: with these places, each fixed or free, and what
    the person said of it. A pseudonym that was only worked out anew does
    not count."""

    def said(group: Group):
        return group.entity, tuple((place.key, place.fixed) for place in group.places)

    had = {said(group) for group in before}
    return next((group for group in after if said(group) not in had), None)


def dismiss(interview: Interview, findings: list[Evidence], spans: list[Span]) -> Interview:
    """The person says that the words of each span are not personal data.
    Words that no detector found have nothing to say no to: what the person
    marked there only goes."""

    transcript = interview.transcript
    found = {word.id for finding in findings for word in span_words(transcript, finding.span)}
    answered = [
        span for span in spans if any(word.id in found for word in span_words(transcript, span) or ())
    ]
    by_hand = {mention.span for mention in interview.mentions} & set(spans) - set(answered)
    for span in by_hand:
        interview = actions.remove_mention(interview, span)
    return actions.dismiss(interview, answered, PERSONAL_DATA)


def _group(interview: Interview, findings: list[Evidence], language: Language, key: str) -> Group:
    found = groups(interview, open_findings(interview, findings), language)
    for group in found:
        if group.key == key:
            return group
    raise EditError(f"no group {key}")


def _saved(interview: Interview, group: Group, new: bool = False) -> tuple[Interview, EntityId]:
    """The interview with the group saved, and its entity. A group nobody
    saved becomes an entity, masked, with every place it shows; one that
    was saved is left as it is, unless `new`: then the free places it shows
    are fixed in it."""

    if group.entity is None:
        entity = interview.next_entity_id
        spans = [place.span for place in group.places if place.span]
        speakers = [place.speaker for place in group.places if place.speaker]
        return actions.add_entity(interview, spans, group.category, speakers=speakers), entity
    return _fixed(interview, group.free if new else (), group.entity.id), group.entity.id


def _fixed(interview: Interview, places: Iterable[Place], entity: EntityId) -> Interview:
    places = list(places)
    if not places:
        return interview
    spans = [place.span for place in places if place.span]
    speakers = [place.speaker for place in places if place.speaker]
    return actions.add_mentions(interview, spans, entity, speakers)


def _decided(interview: Interview, group: Group, decision: Decision) -> tuple[Interview, EntityId]:
    interview, entity = _saved(interview, group, new=True)
    return actions.set_decision(interview, entity, decision), entity


def mark(interview: Interview, span: Span, category: str, language: Language) -> Interview:
    """The person points at words the program did not find. No detector
    found the place, so it cannot be free: it is fixed in the entity of
    this category that it reads alike with, else in a new one, which is
    masked. So is every other place where the same words stand."""

    return actions.mark(interview, span, category, _reads_like(interview, span, category, language))


def _reads_like(interview: Interview, span: Span, category: str, language: Language) -> EntityId | None:
    """The entity that words of this category would show in if they were a
    free place; None if they read like none."""

    places = _places(interview, [Evidence(span, category, HAND)], language)
    asked = next(place for place in places if place.entity is None and place.place.span == span)
    return _home(asked, places, interview)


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

    @property
    def kind(self) -> str:
        return _base(self.category)


def _reading(text: str, language: Language) -> Reading:
    return tuple(base_forms(word, language) for word in WORD.findall(text))


def _same(one: Reading, other: Reading) -> bool:
    """Whether two wordings are forms of one: word by word, some base form
    in common."""

    return len(one) == len(other) and all(left & right for left, right in zip(one, other))


def _part_of(part: Reading, whole: Reading, kind: str) -> bool:
    """Whether the first wording is a single word of the second, a name of
    this kind given in part."""

    return kind in IN_PARTS and len(part) == 1 < len(whole) and any(part[0] & word for word in whole)


def _alike(one: Reading, other: Reading, kind: str) -> bool:
    """Whether two wordings of this kind may name one thing."""

    return _same(one, other) or _part_of(one, other, kind) or _part_of(other, one, kind)


def _nearest(place: _Read, fits: list[_Read]) -> _Read | None:
    """Of the places a place could go with, given in the order of the text,
    the nearest before it, else the first after it."""

    before = [other for other in fits if other.at <= place.at]
    return before[-1] if before else fits[0] if fits else None


def _places(interview: Interview, open: Iterable[Evidence], language: Language) -> list[_Read]:
    """Every place, fixed and free, in the order of the text."""

    transcript = interview.transcript

    def where(span: Span) -> tuple[int, int, int]:
        turn, first = transcript.positions[span[0]]
        return turn, first, transcript.positions[span[1]][1]

    def as_read(place: Place, category: str, at, entity=None, apart=frozenset()) -> _Read:
        return _Read(place, category, entity, apart, at, _reading(place.text, language))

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

    fits = [
        other
        for other in places
        if other.entity is not None
        and other.entity not in place.apart
        and _base(interview.entities[other.entity].category) == place.kind
        and _alike(place.reading, other.reading, place.kind)
    ]
    nearest = _nearest(place, fits)
    return nearest and nearest.entity


def _among_themselves(loose: list[_Read]) -> list[list[_Read]]:
    """The free places that fit no entity, given in the order of the text,
    in groups. The places that are forms of one wording are a group. A
    single word of a name then goes with the name, as it would with an
    entity: with the place it is a part of that is nearest before it, else
    the first after it."""

    gathered: list[list[_Read]] = []
    for place in loose:
        group = next(
            (
                group
                for group in gathered
                if group[0].kind == place.kind and any(_same(place.reading, other.reading) for other in group)
            ),
            None,
        )
        if group is None:
            gathered.append([place])
        else:
            group.append(place)
    of = {id(place): group for group in gathered for place in group}
    for place in loose:
        whole = _nearest(
            place,
            [other for other in loose if other.kind == place.kind and _part_of(place.reading, other.reading, place.kind)],
        )
        if whole is not None:
            of[id(place)].remove(place)
            of[id(whole)].append(place)
    return [sorted(group, key=lambda place: place.at) for group in gathered if group]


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
