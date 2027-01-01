"""The process that transcribes one recording: it takes the recording
through the stages of the package, reads the words from the table of the
speech model and joins them into turns.

    python -m alumenans.transcription.worker --language ru transcribe rec.m4a

It reports as a job does (see `alumenans.jobs`): JSON lines on standard
output. The transcript and the table are sent in the "result" message and
are not written to a file, so that no unencrypted copy of the interview is
left on disk. With `--output`, for use from the command line, they are
written to that file instead.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Sequence

from alumenans import jobs, languages, media, models
from alumenans.document.speech_table import SpeechTable
from alumenans.i18n import t
from alumenans.media import MediaError
from alumenans.models import Speech
from alumenans.text import ends_sentence
from alumenans.transcription import MAX_SPEAKERS, MIN_SPEAKERS, Report, TranscriptionError
from alumenans.transcription import audio, decoding, diarization, recognition
from alumenans.transcription.audio import SAMPLE_RATE
from alumenans.transcription.decoding import TimedWord

log = logging.getLogger(__name__)

# The fraction of the whole job at which decoding ends, and the one at which
# recognition ends when diarization follows it. Diarization took about twice
# as long as recognition where it was measured.
AUDIO_END = 0.05
RECOGNITION_END = 0.40
# The speech model writes a dash where it hears a new utterance begin.
_DASH = "—"
# Two or more of the marks that stand after a word, in a row.
_MARKS = re.compile(r"[.,?!]{2,}")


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


@dataclass(frozen=True)
class Transcription:
    """What a transcription gives: the duration of the recording, in
    seconds, its turns, and the table of the speech model that the words
    were read from."""

    duration: float
    turns: tuple[Turn, ...]
    table: SpeechTable

    def as_json(self) -> dict:
        """Returns the transcription as it is sent to the app and written
        to a file. A turn carries its start, its end and its text besides
        its words, for a reader that does not need the words."""

        return {
            "duration": self.duration,
            "table": self.table.as_json(),
            "turns": [
                {
                    "speaker": turn.speaker,
                    "start": turn.start,
                    "end": turn.end,
                    "text": turn.text,
                    "words": [asdict(word) for word in turn.words],
                }
                for turn in self.turns
            ],
        }


def transcribe(sources: Sequence[Path], speech: Speech, speakers: int, report: Report) -> Transcription:
    """Transcribes the recording in the files `sources`, in which `speakers`
    people speak, with the speech model `speech`. Several files are
    transcribed as one conversation. `report` is told how far the whole
    transcription is.

    Raises MediaError if a file cannot be a recording, and
    TranscriptionError if the recording cannot be transcribed."""

    paths = [media.validate(source) for source in sources]
    if models.missing((*models.SHARED, speech.model)):
        raise TranscriptionError(t("transcription.models_missing"))

    samples = audio.decode(paths, _stage(report, 0.0, AUDIO_END))
    report(t("transcription.finding_pauses"), AUDIO_END)
    speech_ranges = audio.speech_ranges(samples)
    recognized = RECOGNITION_END if speakers > 1 else 1.0
    table = recognition.recognize(samples, speech_ranges, speech, _stage(report, AUDIO_END, recognized))
    words = [replace(word, text=one_mark(word.text)) for word in decoding.words(table)]
    if not words:
        raise TranscriptionError(t("transcription.no_text"))
    said_by = diarization.diarize(samples, words, speakers, _stage(report, recognized, 1.0))
    turns = turns_of(words, said_by)
    if not turns:
        # Every word was a dash that opens an utterance.
        raise TranscriptionError(t("transcription.no_text"))
    return Transcription(len(samples) / SAMPLE_RATE, tuple(turns), table)


def one_mark(text: str) -> str:
    """Returns the text of a word with every run of marks after it written
    as one mark. The speech model writes two full stops after a word that
    is cut off, where people write an ellipsis, and the most probable
    spelling of a wording sometimes has a mark twice ("no,,") or two marks
    that say different things ("tell?.").

    The run becomes the strongest of its marks: a question mark or an
    exclamation mark, then an ellipsis, which two or more full stops are,
    then a full stop, then a comma. An ellipsis is written as three full
    stops, as a person types it."""

    def strongest(run: re.Match) -> str:
        mark = next(mark for mark in ("?", "!", "..", ".", ",") if mark in run.group())
        return "..." if mark == ".." else mark

    return _MARKS.sub(strongest, text)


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


def _stage(report: Report, start: float, end: float) -> Report:
    """Returns the function through which a stage reports. The stage
    covers the whole job from the fraction `start` to the fraction `end`."""

    def stage(message: str, fraction: float | None) -> None:
        report(message, None if fraction is None else start + (end - start) * fraction)

    return stage


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Transcribes a recording on this machine")
    parser.add_argument(
        "--language",
        required=True,
        help="the code of the language of the recording, as a language pack has it",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="say whether the models of the language are there")
    run = commands.add_parser("transcribe", help="transcribe a recording")
    run.add_argument("source", type=Path, nargs="+", help="the file of the recording, or its several files")
    run.add_argument(
        "--output",
        type=Path,
        help="write the result to this file (without it the result goes to standard output)",
    )
    run.add_argument(
        "--speakers",
        type=int,
        default=2,
        choices=range(MIN_SPEAKERS, MAX_SPEAKERS + 1),
        help="how many people speak in the recording",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    reporter = jobs.Reporter(jobs.open_channel())
    # This process loads models and must not reach the network.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    try:
        speech = languages.get(arguments.language).speech
        if speech is None:
            raise TranscriptionError(t("transcription.no_speech_model"))
        if arguments.command == "check":
            ready = not models.missing((*models.SHARED, speech.model))
            reporter.send({"type": "check", "ready": ready})
            return 0 if ready else 1

        output = None if arguments.output is None else arguments.output.expanduser().resolve()
        if output is not None:
            # Before the work, so that a folder that cannot be made fails at once.
            output.parent.mkdir(parents=True, exist_ok=True)
        result = transcribe(arguments.source, speech, arguments.speakers, reporter.progress).as_json()
        if output is None:
            reporter.result(transcript=result)
        else:
            output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            reporter.result(output=str(output))
        return 0
    except (TranscriptionError, MediaError) as error:
        reporter.error(str(error))
        return 1
    except Exception as error:
        # For the log: the app logs what a job writes to standard error.
        log.exception("the transcription failed")
        reporter.error(str(error)[:600] or type(error).__name__)
        return 1


if __name__ == "__main__":
    sys.exit(main())
