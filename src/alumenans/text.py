"""Text of any language: what a word is, and what of it is heard.

Letters are told by their Unicode category, never by spelling out an
alphabet: a pattern like "[A-Za-z]" silently drops the letters of the
next language.
"""

import re

# A letter of any script.
_LETTER = r"[^\W\d_]"

# A word: letters, with hyphens and apostrophes allowed inside it.
WORD = re.compile(rf"{_LETTER}+(?:['’-]{_LETTER}+)*")


def letters(text: str) -> str:
    """The letters and digits of a word, lowercased: what is heard.

    "Hello," and "hello" have the same letters. Used to tell a change of
    case or punctuation from a change of the word itself, and to weigh
    words when time is divided among them. Works by Unicode category, so
    it is the same for every alphabet."""

    return "".join(character for character in text if character.isalnum()).casefold()


def bare(text: str) -> str:
    """The word without the punctuation at its edges: "Hello," → "Hello"."""

    first = 0
    last = len(text)
    while first < last and not text[first].isalnum():
        first += 1
    while last > first and not text[last - 1].isalnum():
        last -= 1
    return text[first:last]
