"""Proofreading support: which words of a transcript a person should look at.

Sources look at a transcript one turn at a time and give evidence: a span
of words, and how sure the source is that they are wrong. The policy turns
the evidence into flags, at most one on a span, and suggests what to write
instead where the speech model itself had other wordings.

    transcript ──▶ sources ──▶ evidence ──┐
       lexicon ──┘                        ├──▶ policy ──▶ flags
                 the person's dismissals ─┤
       the model's other wordings ────────┘
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Iterable, Mapping, Sequence

from alumenans.document.interview import Dismissal, Hint
from alumenans.document.transcript import (
    Span, Transcript, Turn, Word, WordId, span_words,
)
from alumenans.lexicon import Lexicon
from alumenans.text import bare

if TYPE_CHECKING:
    from alumenans.transcription.decoding import OtherWording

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
# to the wording written. A flag suggests at most MOST_SUGGESTIONS wordings.
SUGGESTION_SHARE = 0.01
MOST_SUGGESTIONS = 5


# The type of the function that gives the other wordings that the speech
# model considered for a word, most probable first.
OtherWordings = Callable[[Word], "Sequence[OtherWording]"]


def no_wordings(word: Word) -> Sequence[OtherWording]:
    """Gives no other wordings: for a transcript whose speech table is
    not kept."""

    return ()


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
    suggestions: tuple[str, ...] = ()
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
    transcript: Transcript,
    lexicon: Lexicon,
    dismissals: Iterable[Dismissal] = (),
    other_wordings: OtherWordings = no_wordings,
) -> list[Evidence]:
    """The flags on a transcript, in its order. `other_wordings` gives
    the speech model's other wordings of a word, which the suggestions
    are taken from."""

    evidence = [
        item for turn in transcript.turns for source in SOURCES for item in source(turn, lexicon)
    ]
    return flags(evidence, {word.id: word for word in transcript.words()}, lexicon, dismissals, other_wordings)


def flags(
    evidence: Iterable[Evidence],
    words: Mapping[WordId, Word],
    lexicon: Lexicon,
    dismissals: Iterable[Dismissal] = (),
    other_wordings: OtherWordings = no_wordings,
) -> list[Evidence]:
    """Decides which spans get a flag, with what score and what suggestions.
    Returns the flags in the order of the transcript.

    This function is the policy of proofreading. The sources only give
    evidence, and every decision about that evidence is made here, so a
    change of policy is a change to this function and to the constants
    above. The current policy rests on the measurements on the corpus
    (`tools/corpus.py flags`):

    * A word that is not in the lexicon gets a flag, whatever the speech
      model's confidence was and whoever wrote the word. The score of the
      flag is the model's doubt, but never less than UNKNOWN_FLOOR.
    * A word that is in the lexicon gets no flag, however much the model
      doubted it. At every confidence, fewer than half of such words are
      wrong.
    * A flag suggests the other wordings that `_suggestions` chooses
      among those that `other_wordings` gives for the word.

    A span that the user dismissed gets no flag. The `because` of a flag
    is the evidence that its score comes from. `words` maps the
    identifier of each word of the transcript to the word, in the order
    of the transcript."""

    said: dict[Span, dict[str, Evidence]] = {}
    for item in evidence:
        said.setdefault(item.span, {})[item.source] = item
    dismissed = {dismissal.span for dismissal in dismissals if dismissal.of == Hint.PROOFREADING}
    order = {word: place for place, word in enumerate(words)}

    found = []
    for span in sorted(said.keys() - dismissed, key=lambda span: order[span[0]]):
        doubt = said[span].get(SPEECH_MODEL)
        unknown = said[span].get(LEXICON)
        if unknown is None:
            continue
        suggestions = _suggestions(words[span[0]], lexicon, other_wordings)
        if doubt is None or doubt.score <= UNKNOWN_FLOOR:
            flag = Evidence(span, POLICY, UNKNOWN_FLOOR, suggestions, (unknown,))
        else:
            flag = Evidence(span, POLICY, doubt.score, suggestions, (unknown, doubt))
        found.append(flag)
    return found


def _suggestions(word: Word, lexicon: Lexicon, other_wordings: OtherWordings) -> tuple[str, ...]:
    """Returns what to suggest for a word that is not in the lexicon: the
    speech model's other wordings that are made of lexicon words and are
    probable enough, most probable first, and at most MOST_SUGGESTIONS of
    them. A wording that only writes a hyphenated word as separate words
    is not suggested.

    A wording is chosen by what it says, and only a chosen one is asked
    for its spelling, which takes a search of the speech model's table."""

    apart = [part.casefold() for part in bare(word.text).split("-")]
    suggested: list[str] = []
    for other in other_wordings(word):
        if other.share < SUGGESTION_SHARE or len(suggested) == MOST_SUGGESTIONS:
            break
        parts = other.text.split()
        if not all(map(lexicon.knows, parts)) or parts == apart:
            continue
        # The model may spell a word with a mark inside it ("the.m"), and
        # that is no suggestion.
        spelled = other.spelled
        if spelled is not None and all(map(lexicon.knows, spelled.split())):
            suggested.append(spelled)
    return tuple(suggested)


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
        "suggestions": list(flag.suggestions),
    }
