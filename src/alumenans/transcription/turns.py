"""Turns: the recognized words, joined into turns by their speakers."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Sequence

from alumenans.text import ends_sentence
from alumenans.transcription.decoding import TimedWord

# The speech model writes a dash where it hears a new utterance begin.
_DASH = "—"


@dataclass(frozen=True)
class Turn:
    """A run of words that one speaker says."""

    speaker: int
    words: tuple[TimedWord, ...]

    @property
    def start(self) -> float:
        return self.words[0].start

    @property
    def end(self) -> float:
        return max(word.end for word in self.words)

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)


def turns_of(words: Sequence[TimedWord], speakers: Sequence[int]) -> list[Turn]:
    """Joins the words into turns. `speakers` holds the speaker of every
    word, in the order of the words. A turn is a run of words that have
    the same speaker.

    A dash that opens an utterance is dropped: the turn already says who
    speaks. A word opens an utterance if it is the first word, if it follows
    the end of a sentence, or if its speaker is not the speaker of the word
    before it."""

    runs: list[tuple[int, list[TimedWord]]] = []
    before: int | None = None
    opening = True
    for word, speaker in zip(words, speakers):
        opening = opening or speaker != before
        before = speaker
        if opening and word.text.startswith(_DASH):
            word = replace(word, text=word.text.lstrip(_DASH))
        if not word.text:
            # The word was nothing but the dash: the next word opens the utterance.
            continue
        opening = ends_sentence(word.text)
        if runs and runs[-1][0] == speaker:
            runs[-1][1].append(word)
        else:
            runs.append((speaker, [word]))
    return [Turn(speaker, tuple(said)) for speaker, said in runs]
