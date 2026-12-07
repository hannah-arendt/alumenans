"""The lexicon: everything the program takes to be a word.

That is the dictionary of the language, the filler sounds, and the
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

from alumenans.detection.morphology import word_analyzer
from alumenans.document.transcript import bare
from alumenans.paths import RESOURCES

# The public names that ship with the program: one more vocabulary.
SHIPPED_VOCABULARY = RESOURCES / "names-and-organizations.txt"

# Filler sounds, each in one spelling: looked up with hyphens taken out
# and repeated letters folded, so that "э-э-э" and "ээ" are both "э".
FILLERS = frozenset({
    "а", "э", "о", "у", "и", "м", "х",
    "аэ", "эа", "аэа", "эм", "эмэ", "ам", "ум",
    "хм", "мхм", "мг", "мгм", "угу", "ага",
})


class Lexicon:
    """The dictionary, the fillers and the given vocabularies together.
    Each vocabulary is the text of a list."""

    def __init__(self, vocabularies: Iterable[str] = ()) -> None:
        self._entries = frozenset(
            form
            for text in vocabularies
            for word in vocabulary_words(text)
            for form in _base_forms(word)
        )

    def knows(self, word: str) -> bool:
        """Whether this is a word, in any of its forms. Marks at the edges
        and case do not count. Text without a letter is not asked about and
        counts as known."""

        plain = _plain(word)
        return (
            not any(character.isalpha() for character in plain)
            or in_dictionary(plain)
            or re.sub(r"(.)\1+", r"\1", plain.replace("-", "")) in FILLERS
            or not self._entries.isdisjoint(_base_forms(plain))
        )


def study_lexicon(vocabularies: Iterable[str] = ()) -> Lexicon:
    """The lexicon of a study: the shipped vocabulary and the study's own."""

    return Lexicon((SHIPPED_VOCABULARY.read_text(encoding="utf-8"), *vocabularies))


def vocabulary_words(text: str) -> Iterator[str]:
    """The words of a vocabulary. An entry of several words gives each of
    them: the lexicon is asked about one word at a time."""

    for line in text.splitlines():
        if line.lstrip().startswith(("===", "---")):
            continue
        for word in line.replace(",", " ").split():
            if plain := _plain(word):
                yield plain


def _plain(word: str) -> str:
    return bare(word).casefold().replace("ё", "е")


@lru_cache(maxsize=100_000)
def in_dictionary(word: str) -> bool:
    """Whether the dictionary of the language has this word, in any form."""

    return bool(word_analyzer().word_is_known(_plain(word)))


def base_forms(word: str) -> frozenset[str]:
    """What the base form of a word may be; see `_base_forms`."""

    return _base_forms(_plain(word))


@lru_cache(maxsize=100_000)
def _base_forms(plain: str) -> frozenset[str]:
    """What the base form of a word may be, and the word as written. For a
    word the dictionary does not know, such as most names, the base form
    is a guess, and the first guess for a name in an oblique case is often
    not the first guess for the name itself. So two words are taken as
    forms of one word when any of their guesses agree."""

    return frozenset(
        {plain}
        | {parse.normal_form.replace("ё", "е") for parse in word_analyzer().parse(plain)}
    )
