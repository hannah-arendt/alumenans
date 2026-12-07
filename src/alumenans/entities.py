#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One person, one pseudonym.

In a transcript the same person is called in different ways.
While each finding got a pseudonym on its
own, one person turned into five «Персона» ("Person") entries, and the
transcript became unreadable after anonymisation: it was no longer
possible to tell that Person 2 and Person 7 are the same individual.

Here mentions are gathered into entities by two signs:

    forms of one word    «Земфире» and «Земфиру» are one Zemfira;
    containment          Parts of one name.

Two words are forms of one word when any of their possible base forms
agree (`alumenans.lexicon.base_forms`): the same question proofreading
asks.

The last sign is the most useful and the most dangerous. If there are
two versions of Natalya in a conversation, then a lone «Наталья» could
be either of them. It goes with the one that appeared last, and the human
moves it if that is wrong.

An entity is a suggestion, not a decision. A human confirms the
pseudonym anyway, and that same human sees all the forms at once.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Sequence

WORD = re.compile(r"[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё'-]*")

# Kinds of findings where a name can be given in part. Ages and dates
# don't come in parts.
COMPOUND_KINDS = {"person", "org", "place"}

# A wording as the grouping reads it: for each of its words, what the base
# form of that word may be.
Reading = tuple[frozenset[str], ...]


@dataclass
class Entity:
    """One person, one organisation or one place."""

    category: str
    # The ids of its mentions, and their distinct wordings as read.
    mentions: list = field(default_factory=list)
    readings: list[Reading] = field(default_factory=list)


def group_mentions(
    mentions: Sequence[dict],
    *,
    base_forms: Callable[[str], frozenset[str]] | None = None,
) -> list[Entity]:
    """Gathers mentions into entities.

    Input: findings, ``{"id", "cat", "text"}``. Output: entities, in order
    of first appearance in the text. Without `base_forms` a word is a form
    of itself only."""

    forms = base_forms or (lambda word: frozenset({word.lower().replace("ё", "е")}))

    entities: list[Entity] = []
    for finding in mentions:
        kind = str(finding.get("cat") or "")
        text = str(finding.get("text") or "").strip()
        if not text:
            continue
        reading = tuple(forms(word) for word in WORD.findall(text))
        entity = next(
            (
                entity
                for entity in entities
                if entity.category == kind and any(_same(reading, other) for other in entity.readings)
            ),
            None,
        )
        if entity is None:
            entity = Entity(kind)
            entities.append(entity)
        entity.mentions.append(finding.get("id"))
        if reading not in entity.readings:
            entity.readings.append(reading)
    return _merge_by_containment(entities)


def _same(left: Reading, right: Reading) -> bool:
    """Whether two wordings are forms of one: word by word, some base form
    in common."""

    return len(left) == len(right) and all(one & other for one, other in zip(left, right))


def _merge_by_containment(entities: list[Entity]) -> list[Entity]:
    """Parts of one name.

    A part that fits several whole names (a lone given name when two people
    share it) goes with the one that appeared last. The grouping is a
    suggestion, and the person can take the part out of it."""

    def longest(entity: Entity) -> int:
        return max(map(len, entity.readings))

    def base_forms(entity: Entity) -> set[str]:
        return {form for reading in entity.readings for word in reading for form in word}

    whole_names = [entity for entity in entities if longest(entity) > 1]
    absorbed = []
    for part in entities:
        if longest(part) != 1 or part.category not in COMPOUND_KINDS:
            continue
        # One form of the part among the words of the whole name is enough.
        owners = [
            whole
            for whole in whole_names
            if whole.category == part.category and base_forms(part) & base_forms(whole)
        ]
        if owners:
            owners[-1].mentions.extend(part.mentions)
            owners[-1].readings.extend(part.readings)
            absorbed.append(part)
    return [entity for entity in entities if not any(entity is gone for gone in absorbed)]
