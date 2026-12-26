"""Tests of `alumenans.transcription.worker`: the order of the stages, with
stand-ins for them, and the process as a whole on a file that is not there."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from alumenans import jobs
from alumenans.i18n import t
from alumenans.models import Model, Speech
from alumenans.transcription import TranscriptionError
from alumenans.transcription.decoding import TimedWord
from alumenans.transcription.diarization import DiarizedSpan
from alumenans.transcription.worker import build_parser, transcribe

SPEECH = Speech(Model("a-speech-model"), "a-speech-model")
WORDS = [TimedWord(1.0, 2.0, "Вопрос?", 0.9, (("вопрос", 0.5),)), TimedWord(12.0, 13.0, "Ответ.")]
SPANS = [DiarizedSpan(0.0, 10.0, 1), DiarizedSpan(10.0, 30.0, 2)]


def halfway(result):
    """Makes a stand-in for a stage: it reports that it is half done, and
    then that it is done, and returns `result`."""

    def stage(*arguments):
        report = arguments[-1]
        report("Working", 0.5)
        report("Working", 1.0)
        return result

    return stage


class TranscribeTests(unittest.TestCase):
    def transcribed(self, words=WORDS, speakers=2):
        self.reported: list[float | None] = []
        with (
            patch("alumenans.transcription.worker.media.validate", side_effect=Path),
            patch("alumenans.transcription.worker.models.missing", return_value=[]),
            patch("alumenans.transcription.worker.audio.decode", halfway(np.zeros(30 * 16_000, dtype=np.float32))),
            patch("alumenans.transcription.worker.audio.speech_ranges", return_value=[(0.0, 30.0)]),
            patch("alumenans.transcription.worker.recognition.recognize", halfway(words)),
            patch("alumenans.transcription.worker.diarization.diarize", halfway(SPANS)),
        ):
            return transcribe(
                [Path("recording.m4a")], SPEECH, speakers, lambda message, fraction: self.reported.append(fraction)
            )

    def test_the_result_is_the_duration_and_the_turns_with_their_words(self):
        result = self.transcribed().as_json()

        self.assertEqual(result["duration"], 30.0)
        self.assertEqual(
            [(turn["speaker"], turn["start"], turn["end"], turn["text"]) for turn in result["turns"]],
            [(1, 1.0, 2.0, "Вопрос?"), (2, 12.0, 13.0, "Ответ.")],
        )
        self.assertEqual(
            result["turns"][0]["words"],
            [{"start": 1.0, "end": 2.0, "text": "Вопрос?", "confidence": 0.9, "alternatives": (("вопрос", 0.5),)}],
        )
        # It can be sent as JSON.
        json.dumps(result)

    def test_the_stages_report_one_after_another_as_fractions_of_the_whole(self):
        self.transcribed()

        self.assertEqual(self.reported, sorted(self.reported))
        self.assertGreater(self.reported[0], 0.0)
        self.assertEqual(self.reported[-1], 1.0)

    def test_with_one_speaker_recognition_takes_the_rest_of_the_job(self):
        self.transcribed(speakers=1)

        # Decoding, the search for pauses, recognition; diarization, which
        # has nothing to do, reports from the end.
        self.assertEqual(self.reported[4], 1.0)

    def test_a_recording_without_words_is_refused(self):
        with self.assertRaises(TranscriptionError):
            self.transcribed(words=[])

    def test_missing_models_are_refused_before_the_recording_is_read(self):
        with patch("alumenans.transcription.worker.media.validate", side_effect=Path):
            with patch("alumenans.transcription.worker.models.missing", return_value=[SPEECH.model]):
                with patch("alumenans.transcription.worker.audio.decode") as decode:
                    with self.assertRaises(TranscriptionError):
                        transcribe([Path("recording.m4a")], SPEECH, 2, lambda message, fraction: None)
        decode.assert_not_called()


class CommandLineTests(unittest.TestCase):
    def arguments(self, *options):
        return build_parser().parse_args(["--language", "ru", "transcribe", "recording.m4a", *options])

    def test_two_people_speak_unless_told_otherwise(self):
        self.assertEqual(self.arguments().speakers, 2)

    def test_one_speaker_is_allowed_and_none_is_not(self):
        self.assertEqual(self.arguments("--speakers", "1").speakers, 1)
        with self.assertRaises(SystemExit), patch("sys.stderr"):
            self.arguments("--speakers", "0")

    @staticmethod
    def worker(*options):
        """Runs the worker on a recording that is not there, so that it
        stops before it reads any audio."""

        return subprocess.run(
            [
                sys.executable, "-m", "alumenans.transcription.worker",
                "--language", "ru", "transcribe", "no-such-file.m4a", *options,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=jobs.environment(),
            timeout=120,
        )

    def test_the_folder_of_the_output_is_made_before_the_work(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder, "new", "result.json")
            answer = self.worker("--output", str(output))

            self.assertEqual(answer.returncode, 1, answer.stderr[-600:])
            self.assertTrue(output.parent.is_dir())

    def test_a_failure_is_reported_as_an_error_message_of_the_job(self):
        answer = self.worker()

        self.assertEqual(answer.returncode, 1, answer.stderr[-600:])
        self.assertEqual(
            [json.loads(line) for line in answer.stdout.splitlines()],
            [{"type": "error", "message": t("transcription.file_not_found")}],
        )


if __name__ == "__main__":
    unittest.main()
