"""Turns: the recognized words, each given to a speaker, and joined into
turns."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Iterable, Sequence

from alumenans.transcription.decoding import TimedWord
from alumenans.transcription.diarization import DiarizedSpan

# The speech model writes a dash where it hears a new utterance begin.
_DASH = "—"
_ENDS_SENTENCE = re.compile(r"[.!?…](?:[»\"')\]]*)$")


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


def turns_of(words: Iterable[TimedWord], spans: Sequence[DiarizedSpan]) -> list[Turn]:
    """Gives each word the speaker of the span it lies in, and joins the
    words into turns. A turn is a run of words that have the same speaker.

    A dash that opens an utterance is dropped: the turn already says who
    speaks. A word opens an utterance if it is the first word, if it follows
    the end of a sentence, or if its speaker is not the speaker of the word
    before it."""

    runs: list[tuple[int, list[TimedWord]]] = []
    speaker: int | None = None
    opening = True
    for word in words:
        before, speaker = speaker, speaker_of(word, spans)
        opening = opening or speaker != before
        if opening and word.text.startswith(_DASH):
            word = replace(word, text=word.text.lstrip(_DASH))
        if not word.text:
            # The word was nothing but the dash: the next word opens the utterance.
            continue
        opening = bool(_ENDS_SENTENCE.search(word.text))
        if runs and runs[-1][0] == speaker:
            runs[-1][1].append(word)
        else:
            runs.append((speaker, [word]))
    return [Turn(speaker, tuple(said)) for speaker, said in runs]


def speaker_of(word: TimedWord, spans: Sequence[DiarizedSpan]) -> int:
    """Returns the speaker of the span that the word overlaps longest. A
    word that overlaps no span gets the speaker of the nearest one."""

    middle = (word.start + word.end) / 2

    def fit(span: DiarizedSpan) -> tuple[float, float]:
        overlap = max(0.0, min(word.end, span.end) - max(word.start, span.start))
        distance = 0.0 if span.start <= middle <= span.end else min(abs(middle - span.start), abs(middle - span.end))
        return overlap, -distance

    return max(spans, key=fit).speaker
