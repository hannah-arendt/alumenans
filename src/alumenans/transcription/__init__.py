"""Transcription: from the files of a recording to turns of words.

Transcription runs in a process of its own (`worker`), in three stages:

1. `audio` decodes the files into samples and finds where someone speaks.
2. `recognition` cuts the samples into chunks that overlap, and joins what
   the speech model gives for the chunks into one table for the recording
   (`joining`). The words are read from that table (`decoding`).
3. `diarization` tells the voices apart: it says who speaks each word.

The worker then joins the words into turns: a turn is a run of words that
one speaker says. It returns the turns and the table.

The app's own process uses one module of the package, `decoding`: it reads
the other wordings of a word from the table that an interview keeps.
"""

from __future__ import annotations

from typing import Callable

# How many people may speak in one recording.
MIN_SPEAKERS = 1
MAX_SPEAKERS = 10

# The type of the function through which a stage reports its progress. Its
# arguments are a sentence for the user and the fraction of the stage that
# is done, which is None while that is not known.
Report = Callable[[str, float | None], None]


class TranscriptionError(RuntimeError):
    """A recording cannot be transcribed. The message is written for the user."""
