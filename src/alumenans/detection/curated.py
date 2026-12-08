"""The curated list of public names: found, but not masked by default."""

import re
from functools import lru_cache

from alumenans.text import WORD
from alumenans import languages, lexicon
from alumenans.paths import RESOURCES



def base_forms(word):
    # The list is Russian's and is read as Russian until it moves into the
    # pack with the other detectors.
    return lexicon.base_forms(word, languages.get("ru"))


CURATED_PATH = RESOURCES / "names-and-organizations.txt"

# There are no names in the dictionary longer than three words, and
# trying every combination gets more expensive with each extra word.
CURATED_MAX_WORDS = 3


CURATED_KINDS = {"person": "person", "organization": "org"}


# Generic words that are put in front of a name and that are not a name in
# their own right.
GENERIC_WORDS = {
    "фонд", "организация", "проект", "издание", "центр", "движение",
    "инициатива", "ассоциация", "объединение", "группа", "сообщество",
    "телеканал", "канал", "газета", "журнал", "медиа", "нко",
}


@lru_cache(maxsize=1)
def curated_entries() -> tuple[dict, ...]:
    """The shipped list of public names, a line per person or organization,
    each with the kind its section gives it."""

    entries = []
    try:
        # A section is recognized by the word's stem, not by the whole line:
        # the file is edited by hand, and the heading sometimes goes missing,
        # sometimes gets a shorter name. Until a heading has appeared, we
        # treat entries as persons — in a list like this, organizations
        # come second.
        section = "person"
        for raw_line in CURATED_PATH.read_text(
            encoding="utf-8"
        ).splitlines():
            line = raw_line.strip()
            if line.startswith("==="):
                inside = line.strip("= ").upper()
                if "ОРГАНИЗАЦ" in inside:
                    section = "organization"
                elif "ПЕРСОН" in inside:
                    section = "person"
                continue
            if not line or line.startswith("---"):
                continue
            variants = [
                re.sub(r"\s+", " ", value).strip()
                for value in line.split(",")
                if value.strip()
            ]
            if not variants:
                continue
            entries.append(
                {
                    "canonical": variants[0],
                    "aliases": variants[1:],
                    "kind": section,
                }
            )
    except OSError:
        pass

    cleaned_by_key = {}
    for entry in entries:
        canonical = str(entry.get("canonical") or "").strip()
        if not canonical:
            continue
        aliases = [
            str(alias).strip()
            for alias in entry.get("aliases") or []
            if str(alias).strip()
        ]
        kind = str(entry.get("kind") or "term")
        key = (re.sub(r"[^a-zа-я]", "", canonical.lower().replace("ё", "е")), kind)
        current = cleaned_by_key.get(key)
        if current is None:
            cleaned_by_key[key] = {
                "canonical": canonical,
                "aliases": list(dict.fromkeys([canonical, *aliases])),
                "kind": kind,
                "source": "reference",
                "threshold": 0.78 if kind == "organization" else 0.72,
            }
            continue
        current["aliases"] = list(
            dict.fromkeys([*current["aliases"], *aliases])
        )

    return tuple(
        {
            **entry,
            "aliases": tuple(entry["aliases"]),
        }
        for entry in cleaned_by_key.values()
    )


@lru_cache(maxsize=1)
def curated_index():
    """The names of the list by what the base form of their first word may
    be: for each such form, the names as (the possible base forms of each
    word, the kind), in the order of the list.

    A name in a text is rarely in the form the list has it in, so the two
    are compared as the lexicon compares words: they are forms of one word
    when any of their possible base forms agree."""

    index: dict[str, list] = {}
    for entry in curated_entries():
        kind = CURATED_KINDS.get(str(entry.get("kind") or ""))
        if kind is None:
            continue
        for form in (entry.get("canonical"), *(entry.get("aliases") or [])):
            words = WORD.findall(str(form or ""))
            if not words or len(words) > CURATED_MAX_WORDS:
                continue
            name = tuple(base_forms(word) for word in words)
            for form in name[0]:
                index.setdefault(form, []).append((name, kind))
    return index


def curated_spans(text):
    """Finds publicly known names and titles in the text.

    The "names-and-organizations" dictionary was not compiled in order to
    anonymise these, but exactly the opposite. Greenpeace, «Нужна помощь»,
    ОВД-Инфо, Земфира — public organisations and well-known people whom
    the respondent talks about as the subject of conversation. There is no
    point replacing them with pseudonyms: they give nobody away, and the
    transcript becomes unreadable as a result.

    Checked on two anonymisations: of the seven replacements made by a
    person, not one is in the dictionary, while of the fifty or so
    superfluous suggestions the dictionary covers half. A finding from the
    dictionary is offered like any other and the person decides; how
    public names should be treated is to be designed again."""

    index = curated_index()
    if not index:
        return []
    positions = [(m.group(0), m.start(), m.end()) for m in WORD.finditer(text)]
    forms = [base_forms(word) for word, _, _ in positions]

    found = []
    taken = set()
    for length in range(CURATED_MAX_WORDS, 0, -1):
        for start in range(0, len(positions) - length + 1):
            if any(word_index in taken for word_index in range(start, start + length)):
                continue
            kind = next(
                (
                    kind
                    for form in sorted(forms[start])
                    for name, kind in index.get(form, ())
                    if len(name) == length
                    and all(one & other for one, other in zip(name, forms[start : start + length]))
                ),
                None,
            )
            if kind is None:
                continue
            # A name in lower case is most likely not a name: «нужна помощь»
            # ("help needed") and «тебе поверят» ("you will be believed") are
            # real foundations, but the same words very often mean exactly
            # what they say. A capital letter or quotation marks tell one
            # from the other.
            word = positions[start][0]
            before_text = text[max(0, positions[start][1] - 1) : positions[start][1]]
            if not word[:1].isupper() and before_text not in "«\"„":
                continue
            found.append(
                {
                    "start": positions[start][1],
                    "stop": positions[start + length - 1][2],
                    "cat": kind,
                    "by": "словарь",
                }
            )
            taken.update(range(start, start + length))
    return found
