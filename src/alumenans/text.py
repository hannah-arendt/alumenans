"""Text of any language: what a word is, what of it is heard, when two
words are the same, and where a sentence ends.

Letters are told by their Unicode category, never by spelling out an
alphabet: a pattern like "[A-Za-z]" silently drops the letters of the
next language.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from alumenans.languages import Language

# A letter of any script.
_LETTER = r"[^\W\d_]"

# A word: letters, with hyphens and apostrophes allowed inside it.
WORD = re.compile(rf"{_LETTER}+(?:['’-]{_LETTER}+)*")

# Letters in a row, and nothing else: the pieces of a name somebody typed,
# where a hyphen, an underscore or a digit may stand for a space.
LETTERS = re.compile(rf"{_LETTER}+")


# A mark that ends a sentence, and after it any closing quotation marks and
# brackets. The marks are enough for the languages that have packs.
_SENTENCE_END = re.compile(r"[.!?…][»\"')\]]*$")


def letters(text: str) -> str:
    """The letters and digits of a word, lowercased: what is heard.

    "Hello," and "hello" have the same letters. Used to tell a change of
    case or punctuation from a change of the word itself, and to weigh
    words when time is divided among them. Works by Unicode category, so
    it is the same for every alphabet."""

    return "".join(character for character in text if character.isalnum()).casefold()


def bare(text: str) -> str:
    """The word without the punctuation at its edges: "Hello," → "Hello".

    The page's search.js has a copy of this function and of `normalized`: a change
    to one is a change to both, and tests/test_page_logic.py compares them.
    They agree on the letters of the languages that have packs."""

    first = 0
    last = len(text)
    while first < last and not text[first].isalnum():
        first += 1
    while last > first and not text[last - 1].isalnum():
        last -= 1
    return text[first:last]


def normalized(word: str, language: Language) -> str:
    """The form in which two words are compared: without case, and with
    the letters the language writes two ways made one.

    The page's search.js has a copy, as of `bare`. On a few letters of
    other languages, such as "ß", the two differ: `casefold` makes it "ss",
    and the page's toLowerCase leaves it."""

    word = word.casefold()
    for letter, same in language.same_letters.items():
        word = word.replace(letter, same)
    return word


def ends_sentence(word: str) -> bool:
    """Says whether a sentence ends with this word: "home." and "home?)"
    end one, and "home," does not."""

    return bool(_SENTENCE_END.search(word))
