"""Tests of `alumenans.transcription.worker`: the order of the stages, with
stand-ins for them, the turns that are made of the words, and the process
as a whole on a file that is not there."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from alumenans import jobs
from alumenans.document.speech_table import SpeechTable, from_json
from alumenans.i18n import t
from alumenans.models import Model, Speech
from alumenans.transcription import TranscriptionError
from alumenans.transcription.decoding import TimedWord
from alumenans.transcription.worker import build_parser, one_mark, transcribe, turns_of

SPEECH = Speech(Model("a-speech-model"), "a-speech-model")
WORDS = [TimedWord(1.0, 2.0, "Вопрос?", 0.9), TimedWord(12.0, 13.0, "Ответ.")]
# The table of the speech model for a recording of three frames.
TABLE = SpeechTable.of(
    [np.log(np.asarray([[0.9, 0.1], [0.4, 0.6], [0.9, 0.1]], dtype=np.float32))],
    model="a-speech-model",
    pieces=("<blk>", " a"),
    blank=0,
    frame_seconds=0.04,
)
SPEAKERS = [1, 2]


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
            patch("alumenans.transcription.worker.recognition.recognize", halfway(TABLE)),
            patch("alumenans.transcription.worker.decoding.words", return_value=words),
            patch("alumenans.transcription.worker.diarization.diarize", halfway(SPEAKERS)),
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
            [{"start": 1.0, "end": 2.0, "text": "Вопрос?", "confidence": 0.9}],
        )
        self.assertEqual(from_json(result["table"]).frames(0, 3), TABLE.frames(0, 3))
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

    def test_a_run_of_marks_after_a_word_becomes_one_mark(self):
        result = self.transcribed(words=[TimedWord(1.0, 2.0, "well.."), TimedWord(12.0, 13.0, "no,,")])

        self.assertEqual([turn.text for turn in result.turns], ["well...", "no,"])

    def test_a_recording_without_words_is_refused(self):
        with self.assertRaises(TranscriptionError):
            self.transcribed(words=[])

    def test_a_recording_whose_only_words_are_dashes_is_refused(self):
        with self.assertRaises(TranscriptionError) as refused:
            self.transcribed(words=[TimedWord(0.04, 0.08, "—"), TimedWord(12.0, 12.1, "—")])
        self.assertEqual(str(refused.exception), t("transcription.no_text"))

    def test_missing_models_are_refused_before_the_recording_is_read(self):
        with patch("alumenans.transcription.worker.media.validate", side_effect=Path):
            with patch("alumenans.transcription.worker.models.missing", return_value=[SPEECH.model]):
                with patch("alumenans.transcription.worker.audio.decode") as decode:
                    with self.assertRaises(TranscriptionError):
                        transcribe([Path("recording.m4a")], SPEECH, 2, lambda message, fraction: None)
        decode.assert_not_called()


def said(turns):
    return [(turn.speaker, turn.text) for turn in turns]


class TurnsTests(unittest.TestCase):
    def test_a_turn_is_a_run_of_words_with_one_speaker(self):
        turns = turns_of(
            [TimedWord(1, 2, "Первый"), TimedWord(2.1, 3, "вопрос."), TimedWord(10, 11, "Ответ.")],
            [1, 1, 2],
        )

        self.assertEqual(said(turns), [(1, "Первый вопрос."), (2, "Ответ.")])
        self.assertEqual((turns[0].start, turns[0].end), (1, 3))

    def test_a_turn_ends_where_the_speaker_changes_even_inside_a_sentence(self):
        turns = turns_of(
            [
                TimedWord(0.2, 1.0, "Предыдущий"),
                TimedWord(1.0, 1.2, "ответ."),
                TimedWord(1.2, 2.0, "Извини,"),
                TimedWord(2.1, 3.0, "повтори"),
                TimedWord(3.1, 4.5, "пожалуйста."),
                TimedWord(6.1, 6.6, "Угу."),
            ],
            [1, 1, 1, 1, 2, 1],
        )

        self.assertEqual(
            said(turns),
            [(1, "Предыдущий ответ. Извини, повтори"), (2, "пожалуйста."), (1, "Угу.")],
        )

    def test_a_speaker_who_pauses_goes_on_in_the_same_turn(self):
        turns = turns_of(
            [TimedWord(1, 2, "Отписалась."), TimedWord(3.2, 4, "Совсем."), TimedWord(47.4, 49, "Потом")],
            [1, 1, 1],
        )

        self.assertEqual(said(turns), [(1, "Отписалась. Совсем. Потом")])

    def test_a_dash_that_opens_an_utterance_is_dropped_and_another_dash_is_kept(self):
        turns = turns_of(
            [
                TimedWord(1, 2, "Вопрос?"),
                TimedWord(2.1, 2.2, "—"),
                TimedWord(2.2, 3, "Ответ"),
                TimedWord(3.1, 3.2, "—"),
                TimedWord(3.2, 4, "это"),
                TimedWord(4.1, 5, "да."),
                TimedWord(5.2, 5.3, "—"),
                TimedWord(5.3, 6, "Угу."),
                TimedWord(20, 21, "—Ясно."),
            ],
            [1, 2, 2, 2, 2, 2, 2, 2, 1],
        )

        self.assertEqual(said(turns), [(1, "Вопрос?"), (2, "Ответ — это да. Угу."), (1, "Ясно.")])
        self.assertEqual(turns[1].start, 2.2)


class MarksTests(unittest.TestCase):
    def test_two_or_more_full_stops_are_an_ellipsis(self):
        self.assertEqual(one_mark("well.."), "well...")
        self.assertEqual(one_mark("well..."), "well...")
        self.assertEqual(one_mark("uh....."), "uh...")
        self.assertEqual(one_mark("..and"), "...and")

    def test_a_mark_that_is_written_twice_is_written_once(self):
        self.assertEqual(one_mark("no,,"), "no,")

    def test_of_marks_that_differ_the_strongest_is_kept(self):
        self.assertEqual(one_mark("tell?."), "tell?")
        self.assertEqual(one_mark("that.?"), "that?")
        self.assertEqual(one_mark("great!."), "great!")
        self.assertEqual(one_mark("on.,"), "on.")
        self.assertEqual(one_mark("on..,"), "on...")

    def test_other_marks_and_single_marks_stay(self):
        for text in ("end.", "«roses».", "what?»", "3.5", "uh-,", "so,—", "one.two", "—"):
            self.assertEqual(one_mark(text), text)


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
