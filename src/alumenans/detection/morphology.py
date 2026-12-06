"""Dictionary forms, grammar and inflection (Natasha morphology + pymorphy3)."""

import re
import threading
from functools import lru_cache


@lru_cache(maxsize=100_000)
def lemma_of(word: str) -> str:
    """The dictionary form of a word. An unknown word stays as it is."""

    lowered = str(word or "").lower().replace("ё", "е")
    try:
        _, analyzer = morph_tools()
    except Exception:
        return lowered
    if analyzer is None:
        return lowered
    try:
        parsed = analyzer.parse(lowered)
    except Exception:
        return lowered
    if parsed and parsed[0].is_known:
        return parsed[0].normal_form.replace("ё", "е")
    return lowered


# Separate locks: a long load of one model must not hold up the work of
# the other one or of the whole program.
_morph = None


_pymorphy = None


_morph_lock = threading.Lock()
_pymorphy_lock = threading.Lock()


UD_CASE = {"Nom": "nomn", "Gen": "gent", "Dat": "datv",
           "Acc": "accs", "Ins": "ablt", "Loc": "loct"}


def word_analyzer():
    """The dictionary of the language (pymorphy3): whether a word is known,
    its base form, its other forms."""
    global _pymorphy
    with _pymorphy_lock:
        if _pymorphy is None:
            import pymorphy3
            _pymorphy = pymorphy3.MorphAnalyzer()
    return _pymorphy


def morph_tools():
    """Sentence parsing (Natasha) and word inflection (pymorphy3).

    Natasha resolves ambiguity from context: «позвонила Марии» ("called
    Maria") is dative, while «позвонила Мария» ("Maria called") is
    nominative, even though the word on its own can't tell them apart.
    pymorphy3 then puts the substitute into the same case."""
    global _morph
    with _morph_lock:
        if _morph is None:
            from natasha import Segmenter, NewsEmbedding, NewsMorphTagger
            _morph = (Segmenter(), NewsMorphTagger(NewsEmbedding()))
    return _morph, word_analyzer()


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


def grammar_of(text, spans):
    """For each finding, determine its case, number and gender in context."""

    tokens = _tagged(text)
    for span in spans:
        # Take the last content word of the finding: in «Мария Петровна»
        # ("Maria Petrovna") the whole group carries the case, but the tail
        # sets the form.
        inside = [token for token in tokens if token[0] >= span["start"] and token[1] <= span["stop"]]
        chosen = None
        for token in inside:
            if token[2] in ("PROPN", "NOUN", "ADJ"):
                chosen = token
        if chosen is None and inside:
            chosen = inside[-1]
        if chosen is not None:
            span["gram"] = dict(chosen[3])
    return spans


def inflect_word(phrase, gram):
    """Put the substitute into the required form. The number in brackets is left alone."""
    _, pymorphy = morph_tools()
    tail = re.search(r"\s+(\d+)$", phrase)
    stem = phrase[:tail.start()] if tail else phrase
    words = stem.split()
    if not words:
        return phrase

    target = {gram.get("case", "nomn")}
    if gram.get("number") == "plur":
        target.add("plur")

    out = []
    for word in words:
        parsed = pymorphy.parse(word)
        form = parsed[0].inflect(target) if parsed else None
        result = form.word if form else word
        if word[:1].isupper():
            result = result[:1].upper() + result[1:]
        out.append(result)
    return " ".join(out) + (tail.group(0) if tail else "")
