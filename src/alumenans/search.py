"""Finding words in a transcript."""

from __future__ import annotations

from alumenans.document.transcript import Span, Transcript
from alumenans.languages import Language
from alumenans.text import bare, key


def find_words(transcript: Transcript, query: str, language: Language) -> list[Span]:
    """Every place where the words of the query stand in a row inside one
    turn. The query may begin and end in the middle of a word; a span is
    whole words. Places do not overlap each other."""

    wanted = [key(bare(word), language) for word in query.split()]
    found: list[Span] = []
    if not any(wanted):
        return found
    for turn in transcript.turns:
        words = [key(bare(word.text), language) for word in turn.words]
        at = 0
        while at + len(wanted) <= len(words):
            if " ".join(wanted) in " ".join(words[at : at + len(wanted)]):
                found.append((turn.words[at].id, turn.words[at + len(wanted) - 1].id))
                at += len(wanted)
            else:
                at += 1
    return found
