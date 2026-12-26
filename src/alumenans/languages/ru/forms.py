"""A pseudonym in the form of the words it replaces: the grammar of a
sentence from Natasha, the forms of a word from pymorphy3."""

import re
import threading
from functools import lru_cache

from alumenans.languages.ru.dictionary import analyzer
from alumenans.languages.ru.embedding import embedding


# Separate locks: a long load of one model must not hold up the work of
# the other one or of the whole program.
_morph = None
_morph_lock = threading.Lock()


UD_CASE = {"Nom": "nomn", "Gen": "gent", "Dat": "datv",
           "Acc": "accs", "Ins": "ablt", "Loc": "loct"}


def morph_tools():
    """Sentence parsing (Natasha) and word inflection (pymorphy3).

    Natasha resolves ambiguity from context: «позвонила Марии» ("called
    Maria") is dative, while «позвонила Мария» ("Maria called") is
    nominative, even though the word on its own can't tell them apart.
    pymorphy3 then puts the substitute into the same case."""
    global _morph
    with _morph_lock:
        if _morph is None:
            from natasha import Segmenter, NewsMorphTagger
            _morph = (Segmenter(), NewsMorphTagger(embedding()))
    return _morph, analyzer()


@lru_cache(maxsize=4096)
def _tagged(text):
    """The words of a text that have grammar, each as (start, stop, part of
    speech, grammar). Kept by text: the same turn is asked about again
    every time the anonymized text is drawn."""
    from natasha import Doc

    (segmenter, morph), _ = morph_tools()
    doc = Doc(text)
    doc.segment(segmenter)
    doc.tag_morph(morph)
    return tuple(
        (
            token.start,
            token.stop,
            token.pos,
            {
                "case": UD_CASE.get(token.feats.get("Case"), "nomn"),
                "number": "plur" if token.feats.get("Number") == "Plur" else "sing",
                "gender": (token.feats.get("Gender") or "").lower(),
            },
        )
        for token in doc.tokens
        if token.feats
    )


def in_form_of(pseudonym: str, text: str, start: int, stop: int) -> str:
    """The pseudonym in the case and number of the words at these
    characters of the text. A number at its end is left alone."""

    # The last content word sets the form: in a full name the whole group
    # carries the case, and the tail shows it.
    inside = [token for token in _tagged(text) if token[0] >= start and token[1] <= stop]
    chosen = next((token for token in reversed(inside) if token[2] in ("PROPN", "NOUN", "ADJ")), None)
    if chosen is None:
        if not inside:
            return pseudonym
        chosen = inside[-1]
    grammar = chosen[3]

    tail = re.search(r"\s+(\d+)$", pseudonym)
    words = (pseudonym[: tail.start()] if tail else pseudonym).split()
    if not words:
        return pseudonym
    target = {grammar["case"]} | ({"plur"} if grammar["number"] == "plur" else set())
    _, pymorphy = morph_tools()
    out = []
    for word in words:
        parsed = pymorphy.parse(word)
        form = parsed[0].inflect(target) if parsed else None
        result = form.word if form else word
        if word[:1].isupper():
            result = result[:1].upper() + result[1:]
        out.append(result)
    return " ".join(out) + (tail.group(0) if tail else "")
