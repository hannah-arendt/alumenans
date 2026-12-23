"""Finding words in a transcript."""

from __future__ import annotations

from alumenans.document.transcript import Transcript, Turn, word_ranges
from alumenans.languages import Language
from alumenans.text import bare, key

# A place found: its turn's index, and its start and end characters in the turn's text.
Match = tuple[int, int, int]


def find_words(transcript: Transcript, query: str, language: Language) -> list[Match]:
    """Every place where the words of the query stand in a row inside one
    turn. The query may begin and end in the middle of a word. Places do
    not overlap each other."""

    wanted = " ".join(filter(None, (key(bare(word), language) for word in query.split())))
    found: list[Match] = []
    if not wanted:
        return found
    for index, turn in enumerate(transcript.turns):
        compared, origin = _compared(turn, language)
        at = compared.find(wanted)
        while at >= 0:
            end = at + len(wanted)
            found.append((index, origin[at], origin[end - 1] + 1))
            at = compared.find(wanted, end)
    return found


def _compared(turn: Turn, language: Language) -> tuple[str, list[int]]:
    """The turn's words in the form in which they are compared, with a space
    between them, and for each of its characters the place in the turn's
    text it comes from."""

    letters: list[str] = []
    origin: list[int] = []
    for word, (start, _) in zip(turn.words, word_ranges(turn)):
        core = bare(word.text)
        if not core:   # a dash: the words on either side are still in a row
            continue
        if letters:
            letters.append(" ")
            origin.append(start - 1)
        for place, letter in enumerate(core, start + word.text.find(core)):
            # For letters that may become two: "ß" is compared as "ss"
            for compared in key(letter, language):
                letters.append(compared)
                origin.append(place)
    return "".join(letters), origin
