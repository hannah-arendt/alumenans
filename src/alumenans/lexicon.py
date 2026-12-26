"""The lexicon: everything the program takes to be a word.

That is the dictionary of the language, its filler sounds, and
vocabularies: lists of words and names that the dictionary lacks. The
lexicon answers one question: is this a word?
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from alumenans.anonymization import ALL_CATEGORIES
from alumenans.languages import Language
from alumenans.text import WORD, bare, normalized


@dataclass(frozen=True, slots=True)
class Entry:
    """A word or a name of a vocabulary. It is written once, in its base
    form, and covers the word in all its forms."""

    # The ways to write it, the usual one first.
    spellings: tuple[str, ...]
    # The category of personal data that it names: one of
    # `anonymization.ALL_CATEGORIES`. None if it is not known whether the
    # entry is personal data.
    category: str | None = None


@dataclass(frozen=True, slots=True)
class Vocabulary:
    """A list of words and names that the dictionary of a language lacks."""

    entries: tuple[Entry, ...] = ()

    @classmethod
    def of(cls, words: Iterable[str]) -> Vocabulary:
        """Makes a vocabulary of words whose category is not known."""

        return cls(tuple(Entry((word,)) for word in words))


class Lexicon:
    """The dictionary and the fillers of a language, together with the
    entries of vocabularies."""

    def __init__(self, language: Language, vocabularies: Iterable[Vocabulary] = ()) -> None:
        """Takes every spelling of every entry of `vocabularies` for a
        word. A spelling of several words adds each of them, because the
        lexicon is asked about one word at a time."""

        self.language = language
        self._forms = frozenset(
            form
            for vocabulary in vocabularies
            for entry in vocabulary.entries
            for spelling in entry.spellings
            for word in spelling.split()
            for form in base_forms(word, language)
        )

    def knows(self, word: str) -> bool:
        """Whether this is a word, in any of its forms. Marks at the edges
        and case do not count. Text without a letter is not asked about and
        counts as known."""

        language = self.language
        return (
            not any(character.isalpha() for character in word)
            or in_dictionary(word, language)
            or filler(word, language) is not None
            or not self._forms.isdisjoint(base_forms(word, language))
        )


def study_lexicon(language: Language, vocabulary: Vocabulary = Vocabulary()) -> Lexicon:
    """Makes the lexicon of a study. Its vocabularies are those that ship
    with the language and `vocabulary`, the study's own."""

    return Lexicon(language, (*language.vocabularies, vocabulary))


def read_vocabulary(path: Path) -> Vocabulary:
    """Reads a vocabulary file.

    Each line of the file is an entry: a word or a name, with other
    spellings of it after commas. A heading between "===" gives the
    category of the entries under it: "=== person ===". The entries above
    the first heading have no category, so a file without headings is a
    plain list of words. Raises ValueError if a heading names no category
    of `anonymization.ALL_CATEGORIES`."""

    entries = []
    category = None
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("==="):
            category = line.strip("= ")
            if category not in ALL_CATEGORIES:
                raise ValueError(f"{path.name}: {category!r} is not a category of personal data")
        elif spellings := tuple(filter(None, map(str.strip, line.split(",")))):
            entries.append(Entry(spellings, category))
    return Vocabulary(tuple(entries))


def in_dictionary(word: str, language: Language) -> bool:
    """Whether the dictionary of the language has this word, in any form.
    Never, for a language without a dictionary."""

    return language.dictionary is not None and language.dictionary.knows(_plain(word, language))


def base_forms(word: str, language: Language) -> frozenset[str]:
    """What the base form of a word may be, and the word as written. Two
    words are taken as forms of one word when any of these agree. Without
    a dictionary a word is a form of itself only."""

    return _base_forms(_plain(word, language), language)


# A wording as it is compared with another: for each of its words, what
# the base form of that word may be.
Reading = tuple[frozenset[str], ...]


def reading(wording: str, language: Language) -> Reading:
    """Returns the reading of a wording: the possible base forms of each
    of its words (`alumenans.text.WORD`), in their order."""

    return tuple(base_forms(word, language) for word in WORD.findall(wording))


def agree(one: Reading, other: Reading) -> bool:
    """Whether two wordings are forms of one wording: they have the same
    number of words and, word by word, some base form in common."""

    return len(one) == len(other) and all(left & right for left, right in zip(one, other))


def filler(word: str, language: Language) -> str | None:
    """The one spelling of a filler sound, however long it was drawn out:
    "mm-hm" and "mmhm" are the same sound. None for a word that is not a
    filler of the language."""

    folded = re.sub(r"(.)\1+", r"\1", _plain(word, language).replace("-", ""))
    return folded if folded in language.fillers else None


def _plain(word: str, language: Language) -> str:
    return normalized(bare(word), language)


@lru_cache(maxsize=100_000)
def _base_forms(plain: str, language: Language) -> frozenset[str]:
    if language.dictionary is None:
        return frozenset({plain})
    return frozenset({plain}) | {normalized(form, language) for form in language.dictionary.base_forms(plain)}
