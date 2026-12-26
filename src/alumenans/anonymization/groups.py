"""The groups an interview names: what the anonymization key shows.

An occurrence is a run of words that names something, or a speaker's name,
which is read as if it stood before each of that speaker's turns. An occurrence
is fixed when the person put it in an entity; otherwise it is free: an open
finding, or the name of a speaker that no entity holds yet.

A group is how occurrences are shown together: an entity's occurrences plus the
free occurrences that read like them, or free occurrences alone. Fixed
occurrences stay where the person put them. Free occurrences are grouped by how
they read, around the fixed ones, each time anew: groups are computed when they
are shown and never stored. So is the pseudonym of a group for which the person
typed none.

Two occurrences read alike when they are forms of one wording ("Zemfira" in two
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

from alumenans.anonymization import PERSON, base
from alumenans.anonymization.findings import Evidence, open_findings
from alumenans.document import interview as actions
from alumenans.document.editing import EditError
from alumenans.document.interview import (
    Decision,
    Entity,
    EntityId,
    Hint,
    Interview,
    Masked,
    Visible,
)
from alumenans.document.transcript import Span, Transcript, span_words
from alumenans.languages import Language
from alumenans.lexicon import Reading, agree, reading
from alumenans.text import bare, normalized

# The categories in which a name can be given in part. Ages and dates do not
# come in parts.
IN_PARTS = {"person", "org", "place"}


@dataclass(frozen=True, slots=True)
class Occurrence:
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
    # None for a group nobody saved: all its occurrences are free.
    entity: Entity | None
    category: str
    # In the order of the text.
    occurrences: tuple[Occurrence, ...]
    # What its occurrences are replaced by if it is masked: the pseudonym the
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
        saved is called by its first occurrence."""

        return entity_key(self.entity.id) if self.entity else self.occurrences[0].key

    @property
    def free(self) -> tuple[Occurrence, ...]:
        return tuple(occurrence for occurrence in self.occurrences if not occurrence.fixed)

    @property
    def wordings(self) -> list[str]:
        """How it is called, each wording once, in the order of the text."""

        return list(dict.fromkeys(bare(occurrence.text) for occurrence in self.occurrences))


def groups(interview: Interview, open: Iterable[Evidence], language: Language) -> list[Group]:
    """The groups of the interview, given the findings the person has not
    decided on, in the order in which they are first named in the text.

    A free occurrence goes to the entity that has an occurrence it reads alike
    with: the nearest such occurrence before it in the text, else the first
    after it. Entities it was moved out of are left out. The free occurrences
    that fit no entity are grouped among themselves, by the same rule."""

    occurrences = _occurrences(interview, open, language)
    gathered: dict[EntityId, list[_Read]] = {entity: [] for entity in interview.entities}
    loose = []
    for occurrence in occurrences:
        home = occurrence.entity if occurrence.entity is not None else _home(occurrence, occurrences, interview)
        if home is None:
            loose.append(occurrence)
        else:
            gathered[home].append(occurrence)
    found = [(interview.entities[entity], members) for entity, members in gathered.items()]
    found += [(None, members) for members in _among_themselves(loose)]
    found.sort(key=lambda group: group[1][0].at)
    return [
        Group(
            entity,
            entity.category if entity else members[0].category,
            tuple(member.occurrence for member in members),
            pseudonym,
            members[0].at,
        )
        for (entity, members), pseudonym in zip(found, _pseudonyms(found, language))
    ]


def masks(groups: Iterable[Group]) -> dict[EntityId, str]:
    """For each entity that is masked, the pseudonym in its base form."""

    return {group.entity.id: group.pseudonym for group in groups if group.masked}


def name(group: Group, language: Language) -> str:
    """What the group is called in the anonymization key: the name the person gave it,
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
    plain = [normalized(bare(word), language) for word in wording.split()]
    return all(
        word in {normalized(form, language) for form in language.dictionary.base_forms(word)}
        for word in plain
    )


# ---------------------------------------------------------------------------
# What a person does to a group
#
# Each gives the interview after it, and the entity the step was about.
# Selecting saves nothing. Any change to a group saves that group, and a group
# saved for the first time is masked. Saving a group fixes the occurrences it
# shows at that moment.
# ---------------------------------------------------------------------------


def mask(
    interview: Interview, findings: list[Evidence], language: Language, key: str, pseudonym: str | None
) -> tuple[Interview, EntityId]:
    """Masks a group, with every occurrence it shows: under the pseudonym the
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
    """Leaves a group visible, with every occurrence it shows."""

    return _decided(interview, _group(interview, findings, language, key), Visible())


def take_in(
    interview: Interview, findings: list[Evidence], language: Language, key: str
) -> tuple[Interview, EntityId]:
    """Fixes the occurrences a group shows in it. A group nobody saved is saved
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
    decision, and takes every occurrence that either shows."""

    gone = _group(interview, findings, language, key)
    kept = _group(interview, findings, language, into)
    if gone.key == kept.key:
        raise EditError("a group is not joined with itself")
    interview, entity = _saved(interview, kept, new=True)
    if gone.entity:
        interview = actions.join_entities(interview, gone.entity.id, entity)
    return _fixed(interview, gone.occurrences if gone.entity is None else gone.free, entity), entity


def rename(
    interview: Interview, findings: list[Evidence], language: Language, key: str, name: str
) -> tuple[Interview, EntityId]:
    """The person gives a group a name of their own; a blank one gives it
    back the name taken from the text."""

    interview, entity = _saved(interview, _group(interview, findings, language, key))
    return actions.rename(interview, entity, name), entity


def move_out(
    interview: Interview, findings: list[Evidence], language: Language, occurrence: str
) -> tuple[Interview, EntityId]:
    """The person moves an occurrence out of its group. The group it leaves is
    saved, the occurrence is not of it from now on, and it is free again: the
    grouping says where it shows, and nothing is saved there.

    Words that no detector found cannot be free. They are fixed at once in
    the entity they read alike with, else in a new one."""

    group, moved = _occurrence(interview, findings, language, occurrence)
    if len(group.occurrences) < 2:
        raise EditError("the only occurrence of a group is not moved out of it")
    interview, entity = _saved(interview, group)
    # A new occurrence of a saved group was never fixed in it: it is only kept
    # apart from now on.
    if moved.span is None:
        return actions.keep_apart(interview, entity, speakers=[moved.speaker]), entity
    interview = actions.keep_apart(interview, entity, [moved.span])
    if not _found(interview.transcript, findings, [moved.span]):
        home = _reads_like(interview, moved.span, group.category, language)
        if home is None:
            interview = actions.add_entity(interview, [moved.span], group.category)
        else:
            interview = actions.add_mentions(interview, [moved.span], home)
    return interview, entity


def move_occurrence(
    interview: Interview, findings: list[Evidence], language: Language, occurrence: str, into: str
) -> tuple[Interview, EntityId]:
    """The person puts an occurrence into a group they name. Both groups are
    saved by it: the one it leaves, if occurrences are left in it, and the one
    it goes to, where it is fixed. The step is about the group it left,
    else about the one it went to."""

    group, moved = _occurrence(interview, findings, language, occurrence)
    target = _group(interview, findings, language, into)
    if group.key == target.key:
        raise EditError("the occurrence is in that group")
    left = None
    if len(group.occurrences) > 1:
        interview, left = _saved(interview, group)
    interview, entity = _saved(interview, target)
    return _fixed(interview, [moved], entity), left or entity


def _occurrence(
    interview: Interview, findings: list[Evidence], language: Language, key: str
) -> tuple[Group, Occurrence]:
    for group in groups(interview, open_findings(interview, findings), language):
        for occurrence in group.occurrences:
            if occurrence.key == key:
                return group, occurrence
    raise EditError(f"no occurrence {key}")


def differing(before: list[Group], after: list[Group]) -> Group | None:
    """The first group of `after`, in the order of the text, that `before`
    did not have as it is: with these occurrences, each fixed or free, and what
    the person said of it. A pseudonym that was only worked out anew does
    not count."""

    def said(group: Group):
        return group.entity, tuple((occurrence.key, occurrence.fixed) for occurrence in group.occurrences)

    had = {said(group) for group in before}
    return next((group for group in after if said(group) not in had), None)


def dismiss(interview: Interview, findings: list[Evidence], spans: list[Span]) -> Interview:
    """The person says that the words of each span are not personal data.
    Words that no detector found have nothing to say no to: what the person
    marked there only goes."""

    try:
        answered = _found(interview.transcript, findings, spans)
    except LookupError as error:
        raise EditError(str(error)) from None
    by_hand = {mention.span for mention in interview.mentions} & set(spans) - set(answered)
    for span in by_hand:
        interview = actions.remove_mention(interview, span)
    return actions.dismiss(interview, answered, Hint.PERSONAL_DATA)


def _found(transcript: Transcript, findings: list[Evidence], spans: Iterable[Span]) -> list[Span]:
    """Returns the spans that have a word of a finding: the search found
    them, so the user can say no to them."""

    found = {word.id for finding in findings for word in span_words(transcript, finding.span)}
    return [span for span in spans if any(word.id in found for word in span_words(transcript, span))]


def _group(interview: Interview, findings: list[Evidence], language: Language, key: str) -> Group:
    found = groups(interview, open_findings(interview, findings), language)
    for group in found:
        if group.key == key:
            return group
    raise EditError(f"no group {key}")


def _saved(interview: Interview, group: Group, new: bool = False) -> tuple[Interview, EntityId]:
    """The interview with the group saved, and its entity. A group nobody saved
    becomes an entity, masked, with every occurrence it shows; one that was
    saved is left as it is, unless `new`: then the free occurrences it shows
    are fixed in it."""

    if group.entity is None:
        entity = interview.next_entity_id
        spans = [occurrence.span for occurrence in group.occurrences if occurrence.span]
        speakers = [occurrence.speaker for occurrence in group.occurrences if occurrence.speaker]
        return actions.add_entity(interview, spans, group.category, speakers=speakers), entity
    return _fixed(interview, group.free if new else (), group.entity.id), group.entity.id


def _fixed(interview: Interview, occurrences: Iterable[Occurrence], entity: EntityId) -> Interview:
    occurrences = list(occurrences)
    if not occurrences:
        return interview
    spans = [occurrence.span for occurrence in occurrences if occurrence.span]
    speakers = [occurrence.speaker for occurrence in occurrences if occurrence.speaker]
    return actions.add_mentions(interview, spans, entity, speakers)


def _decided(interview: Interview, group: Group, decision: Decision) -> tuple[Interview, EntityId]:
    interview, entity = _saved(interview, group, new=True)
    return actions.set_decision(interview, entity, decision), entity


def mark(
    interview: Interview, span: Span, category: str, language: Language
) -> tuple[Interview, EntityId]:
    """The person points at words the program did not find. No detector
    found the occurrence, so it cannot be free: it is fixed in the entity of
    this category that it reads alike with, else in a new one, which is
    masked. So is every other occurrence of the same words."""

    home = _reads_like(interview, span, category, language)
    entity = interview.next_entity_id if home is None else home
    return actions.mark(interview, span, category, home), entity


def _reads_like(interview: Interview, span: Span, category: str, language: Language) -> EntityId | None:
    """The entity that words of this category would show in if they were a
    free occurrence; None if they read like none."""

    return _home(_free(interview, span, category, language), _occurrences(interview, [], language), interview)


# ---------------------------------------------------------------------------
# Reading the occurrences
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Read:
    """An occurrence as the grouping reads it."""

    occurrence: Occurrence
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
        return base(self.category)


def _part_of(part: Reading, whole: Reading, kind: str) -> bool:
    """Whether the first wording is a single word of the second, a name of
    this kind given in part."""

    return kind in IN_PARTS and len(part) == 1 < len(whole) and any(part[0] & word for word in whole)


def _alike(one: Reading, other: Reading, kind: str) -> bool:
    """Whether two wordings of this kind may name one thing."""

    return agree(one, other) or _part_of(one, other, kind) or _part_of(other, one, kind)


def _nearest(occurrence: _Read, fits: list[_Read]) -> _Read | None:
    """Of the occurrences an occurrence could go with, given in the order of
    the text, the nearest before it, else the first after it."""

    before = [other for other in fits if other.at <= occurrence.at]
    return before[-1] if before else fits[0] if fits else None


def _words(
    interview: Interview,
    span: Span,
    category: str,
    language: Language,
    entity: EntityId | None = None,
    apart: frozenset[EntityId] = frozenset(),
) -> _Read:
    """The words of a span as an occurrence: fixed in `entity`, or free if
    there is none."""

    transcript = interview.transcript
    text = " ".join(word.text for word in span_words(transcript, span))
    occurrence = Occurrence(span, None, text, entity is not None)
    return _Read(occurrence, category, entity, apart, transcript.locate(span)[:2], reading(text, language))


def _free(interview: Interview, span: Span, category: str, language: Language) -> _Read:
    """The words of a span as a free occurrence. It is kept apart from every
    entity that the user moved one of its words out of."""

    transcript = interview.transcript
    turn, first, last = transcript.locate(span)
    apart = frozenset(
        moved.entity
        for moved in interview.aparts
        for other, low, high in [transcript.locate(moved.span)]
        if other == turn and low <= last and first <= high
    )
    return _words(interview, span, category, language, apart=apart)


def _occurrences(interview: Interview, open: Iterable[Evidence], language: Language) -> list[_Read]:
    """Every occurrence, fixed and free, in the order of the text."""

    occurrences = [
        _words(interview, mention.span, interview.entities[mention.entity].category, language, mention.entity)
        for mention in interview.mentions
    ]
    occurrences += [_free(interview, finding.span, finding.category, language) for finding in open]
    first_turn: dict[int, int] = {}
    for index, turn in enumerate(interview.transcript.turns):
        first_turn.setdefault(turn.speaker, index)
    for speaker, named in interview.speakers.items():
        category = interview.entities[named.entity].category if named.entity else PERSON
        occurrence = Occurrence(None, speaker, named.name, named.entity is not None)
        at = (first_turn.get(speaker, -1), -1)
        occurrences.append(
            _Read(occurrence, category, named.entity, named.apart, at, reading(named.name, language))
        )
    return sorted(occurrences, key=lambda occurrence: (occurrence.at, occurrence.entity is None))


def _home(occurrence: _Read, occurrences: list[_Read], interview: Interview) -> EntityId | None:
    """The entity a free occurrence shows in; None if it reads like no
    occurrence of an entity it may be in."""

    fits = [
        other
        for other in occurrences
        if other.entity is not None
        and other.entity not in occurrence.apart
        and base(interview.entities[other.entity].category) == occurrence.kind
        and _alike(occurrence.reading, other.reading, occurrence.kind)
    ]
    nearest = _nearest(occurrence, fits)
    return nearest and nearest.entity


def _among_themselves(loose: list[_Read]) -> list[list[_Read]]:
    """The free occurrences that fit no entity, given in the order of the text,
    in groups. The occurrences that are forms of one wording are a group. A
    single word of a name then goes with the name, as it would with an
    entity: with the occurrence it is a part of that is nearest before it, else
    the first after it."""

    gathered: list[list[_Read]] = []
    for occurrence in loose:
        group = next(
            (
                group
                for group in gathered
                if group[0].kind == occurrence.kind
                and any(agree(occurrence.reading, other.reading) for other in group)
            ),
            None,
        )
        if group is None:
            gathered.append([occurrence])
        else:
            group.append(occurrence)
    of = {id(occurrence): group for group in gathered for occurrence in group}
    for occurrence in loose:
        whole = _nearest(
            occurrence,
            [
                other
                for other in loose
                if other.kind == occurrence.kind
                and _part_of(occurrence.reading, other.reading, occurrence.kind)
            ],
        )
        if whole is not None:
            of[id(occurrence)].remove(occurrence)
            of[id(whole)].append(occurrence)
    return [sorted(group, key=lambda occurrence: occurrence.at) for group in gathered if group]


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
