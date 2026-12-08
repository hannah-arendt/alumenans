"""Proofreading support: which words of a transcript a person should look at.

Sources look at a transcript one turn at a time and give evidence: a span
of words, and how sure the source is that they are wrong. The policy turns
the evidence into flags, at most one on a span, and proposes what to write
instead where the speech model itself had another wording.

    transcript ──▶ sources ──▶ evidence ──┐
       lexicon ──┘                        ├──▶ policy ──▶ flags
                 the person's dismissals ─┘
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping

from alumenans.document.interview import PROOFREADING, Dismissal
from alumenans.document.transcript import (
    Span, Transcript, Turn, Word, WordId, span_words,
)
from alumenans.lexicon import Lexicon
from alumenans.text import bare

SPEECH_MODEL = "speech_model"
LEXICON = "lexicon"
POLICY = "policy"

# The numbers of the policy. They come from the measurements on the corpus
# (`tools/corpus.py flags`) and are starting values.
#
# An unknown word is never scored lower than this, however sure the model
# was: even of those it was surest of, a quarter are wrong.
UNKNOWN_FLOOR = 0.25
# Another wording is suggested when it is at least this probable, relative
# to the wording written.
SUGGESTION_SHARE = 0.1


@dataclass(frozen=True, slots=True)
class Evidence:
    """A claim that some words are wrong. A flag is the evidence of the
    policy."""

    # Whole words, inside one turn.
    span: Span
    # SPEECH_MODEL, LEXICON or POLICY.
    source: str
    # From 0 to 1: how sure the source is that the words are wrong.
    score: float
    # What to write instead. Only the policy sets it.
    suggestion: str | None = None
    # What this rests on. Empty for a source.
    because: tuple[Evidence, ...] = ()


def speech_model(turn: Turn, lexicon: Lexicon) -> list[Evidence]:
    """The model was unsure of this word. Says nothing of a word a person
    retyped: such a word has no confidence."""

    return [
        Evidence((word.id, word.id), SPEECH_MODEL, 1 - word.confidence)
        for word in turn.words
        if word.confidence is not None
    ]


def not_in_lexicon(turn: Turn, lexicon: Lexicon) -> list[Evidence]:
    """This is not a known word. Looks at every word, a person's too. Says
    nothing in a language the program has no dictionary of: every word
    would be unknown."""

    if lexicon.language.dictionary is None:
        return []
    return [
        Evidence((word.id, word.id), LEXICON, 1.0)
        for word in turn.words
        if not lexicon.knows(word.text)
    ]


SOURCES = (speech_model, not_in_lexicon)


def check(
    transcript: Transcript, lexicon: Lexicon, dismissals: Iterable[Dismissal] = ()
) -> list[Evidence]:
    """The flags on a transcript, in its order."""

    evidence = [
        item for turn in transcript.turns for source in SOURCES for item in source(turn, lexicon)
    ]
    return flags(evidence, {word.id: word for word in transcript.words()}, lexicon, dismissals)


def flags(
    evidence: Iterable[Evidence],
    words: Mapping[WordId, Word],
    lexicon: Lexicon,
    dismissals: Iterable[Dismissal] = (),
) -> list[Evidence]:
    """Which spans get a flag, with what score and what suggestion.

    * A word that is not in the lexicon, whatever the model's confidence
      and whoever wrote it. Its score is the model's doubt, and at least
      UNKNOWN_FLOOR.

    A word in the lexicon gets no flag, however much the model doubted it:
    at no confidence is even half of such words wrong.

    A flag rests on the evidence that gives it its score. A span the
    person dismissed gets none. `words` are those of the transcript, in
    its order."""

    said: dict[Span, dict[str, Evidence]] = {}
    for item in evidence:
        said.setdefault(item.span, {})[item.source] = item
    dismissed = {dismissal.span for dismissal in dismissals if dismissal.of == PROOFREADING}
    order = {word: place for place, word in enumerate(words)}

    found = []
    for span in sorted(said.keys() - dismissed, key=lambda span: order[span[0]]):
        doubt = said[span].get(SPEECH_MODEL)
        unknown = said[span].get(LEXICON)
        if unknown is None:
            continue
        if doubt is None or doubt.score <= UNKNOWN_FLOOR:
            flag = Evidence(
                span, POLICY, UNKNOWN_FLOOR, _suggestion(words[span[0]], lexicon), (unknown,)
            )
        else:
            flag = Evidence(
                span, POLICY, doubt.score, _suggestion(words[span[0]], lexicon), (unknown, doubt)
            )
        found.append(flag)
    return found


def _suggestion(word: Word, lexicon: Lexicon) -> str | None:
    """For a word that is not in the lexicon: the speech model's most
    probable other wording that is made of lexicon words, if it is probable
    enough. A wording that only writes a hyphenated word as separate words
    is not one."""

    apart = [part.casefold() for part in bare(word.text).split("-")]
    for wording, share in word.alternatives:
        if share < SUGGESTION_SHARE:
            break
        parts = wording.split()
        if all(map(lexicon.knows, parts)) and [part.casefold() for part in parts] != apart:
            return wording
    return None


def shown(flag: Evidence, transcript: Transcript) -> dict:
    """A flag as the window gets it. `text` is what the flag is about: the
    words without the marks around them. `reasons` are the sources the flag
    rests on; what the person reads about the flag is worded from them."""

    first, last = flag.span
    return {
        "id": f"flag-{first}-{last}",
        "span": [first, last],
        "text": bare(" ".join(word.text for word in span_words(transcript, flag.span))),
        "score": round(flag.score, 4),
        "reasons": [item.source for item in flag.because],
        "suggestion": flag.suggestion,
    }
