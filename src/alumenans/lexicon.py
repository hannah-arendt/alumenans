"""The lexicon: everything the program takes to be a word.

That is the dictionary of the language, its filler sounds, and the
vocabularies of the study: lists of words and names that the study adds to
the dictionary. The lexicon answers one question: is this a word?

A vocabulary is a plain list, one word or name per line, with other
spellings after a comma. A line that begins with "===" or "---" is a
heading. An entry is written once, in its base form, and covers the word
in all its forms.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Iterable, Iterator

from alumenans.languages import Language
from alumenans.paths import RESOURCES
from alumenans.text import bare, key

# The public names that ship with the program: one more vocabulary.
SHIPPED_VOCABULARY = RESOURCES / "names-and-organizations.txt"


class Lexicon:
    """The dictionary and the fillers of a language and the given
    vocabularies together. Each vocabulary is the text of a list."""

    def __init__(self, language: Language, vocabularies: Iterable[str] = ()) -> None:
        self.language = language
        self._entries = frozenset(
            form
            for text in vocabularies
            for word in vocabulary_words(text, language)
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
            or not self._entries.isdisjoint(base_forms(word, language))
        )


def study_lexicon(language: Language, vocabularies: Iterable[str] = ()) -> Lexicon:
    """The lexicon of a study: the shipped vocabulary and the study's own."""

    return Lexicon(language, (SHIPPED_VOCABULARY.read_text(encoding="utf-8"), *vocabularies))


def vocabulary_words(text: str, language: Language) -> Iterator[str]:
    """The words of a vocabulary. An entry of several words gives each of
    them: the lexicon is asked about one word at a time."""

    for line in text.splitlines():
        if line.lstrip().startswith(("===", "---")):
            continue
        for word in line.replace(",", " ").split():
            if plain := _plain(word, language):
                yield plain


def in_dictionary(word: str, language: Language) -> bool:
    """Whether the dictionary of the language has this word, in any form.
    Never, for a language without a dictionary."""

    return language.dictionary is not None and language.dictionary.knows(_plain(word, language))


def base_forms(word: str, language: Language) -> frozenset[str]:
    """What the base form of a word may be, and the word as written. Two
    words are taken as forms of one word when any of these agree. Without
    a dictionary a word is a form of itself only."""

    return _base_forms(_plain(word, language), language)


def filler(word: str, language: Language) -> str | None:
    """The one spelling of a filler sound, however long it was drawn out:
    "mm-hm" and "mmhm" are the same sound. None for a word that is not a
    filler of the language."""

    folded = re.sub(r"(.)\1+", r"\1", _plain(word, language).replace("-", ""))
    return folded if folded in language.fillers else None


def _plain(word: str, language: Language) -> str:
    return key(bare(word), language)


@lru_cache(maxsize=100_000)
def _base_forms(plain: str, language: Language) -> frozenset[str]:
    if language.dictionary is None:
        return frozenset({plain})
    return frozenset({plain}) | {key(form, language) for form in language.dictionary.base_forms(plain)}
