"""What to do with the findings the person has not decided on.

A suggestion gathers the open findings that name one thing and proposes
either an entity that exists or a new one with a category and a pseudonym.
Suggestions are computed when they are shown and never stored: accepting
one makes the entity and the mentions (`alumenans.document.interview`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from alumenans.detection.findings import Finding
from alumenans.detection.morphology import lemma_of
from alumenans.document.interview import EntityId, Interview
from alumenans.document.transcript import Span, span_words
from alumenans.entities import group_mentions

# What stands in the text in place of a name of each category. Russian,
# whatever the interface language: it is written into the person's
# documents. A label in brackets is used as it is; the others get a number.
LABELS = {
    "person": "Персона",
    "org": "Организация",
    "contact": "[контакт удалён]",
    "age": "[возраст]",
    "birth": "[дата рождения]",
    "other": "[скрыто]",
    # The search finds a place; the person may say which kind it is.
    "place": "Место",
    "place:country": "Страна",
    "place:region": "Регион",
    "place:city": "Город",
    "place:district": "Район",
    "place:address": "Адрес",
}


@dataclass(frozen=True, slots=True)
class Suggestion:
    # The open findings that belong together, in the order of the text.
    spans: tuple[Span, ...]
    # The entity they seem to name; None if they seem to name a new one,
    # for which the category and the pseudonym are then proposed.
    entity: EntityId | None
    category: str
    pseudonym: str | None


def suggestions(interview: Interview, open: list[Finding]) -> list[Suggestion]:
    """One suggestion for each group of open findings, in the order in
    which the groups first appear."""

    transcript = interview.transcript

    def wording(span: Span) -> str:
        return " ".join(word.text for word in span_words(transcript, span))

    # What the grouping reads: the names of the speakers, then, in the
    # order of the text, the mentions of the entities there are and the
    # open findings. Each as (its words, its entity, its finding).
    named = [(mention.span, mention.entity, None) for mention in interview.mentions]
    named += [(finding.span, None, finding) for finding in open]
    named.sort(key=lambda item: transcript.positions[item[0][0]])
    named = [(wording(span), entity, finding) for span, entity, finding in named]
    named[:0] = [(speaker.name, speaker.entity, None) for speaker in interview.speakers.values()]
    groups = group_mentions(
        [
            {
                "id": index,
                "cat": (finding.category if finding else interview.entities[entity].category).split(":")[0],
                "text": text,
            }
            for index, (text, entity, finding) in enumerate(named)
        ],
        lemma=lemma_of,
    )

    taken = _numbers_in_use(interview)
    result = []
    for group in groups:
        members = [named[index] for index in sorted(group.mentions)]
        findings = [finding for _, _, finding in members if finding]
        if not findings:
            continue
        spans = tuple(finding.span for finding in findings)
        entities = [entity for _, entity, _ in members if entity is not None]
        if entities:
            # The one mentioned last, if the group holds several.
            entity = interview.entities[entities[-1]]
            result.append(Suggestion(spans, entity.id, entity.category, entity.pseudonym))
            continue
        # The first finding that says what kind of place it is decides.
        category = next(
            (finding.category for finding in findings if ":" in finding.category),
            findings[0].category,
        )
        result.append(Suggestion(spans, None, category, _next_pseudonym(category, taken)))
    return result


def next_pseudonym(interview: Interview, category: str) -> str:
    """The pseudonym a new entity of this category would be suggested."""

    return _next_pseudonym(category, _numbers_in_use(interview))


def _next_pseudonym(category: str, taken: dict[str, int]) -> str:
    """The category's label with the number after the highest in `taken`,
    which is counted up; a label in brackets as it is."""

    label = LABELS.get(category, LABELS["other"])
    if label.startswith("["):
        return label
    taken[label] = taken.get(label, 0) + 1
    return f"{label} {taken[label]}"


def _numbers_in_use(interview: Interview) -> dict[str, int]:
    """For each label, the highest number a pseudonym of the interview has."""

    highest: dict[str, int] = {}
    for entity in interview.entities.values():
        numbered = re.fullmatch(r"(.+) (\d+)", entity.pseudonym or "")
        if numbered:
            label = numbered.group(1)
            highest[label] = max(highest.get(label, 0), int(numbered.group(2)))
    return highest
