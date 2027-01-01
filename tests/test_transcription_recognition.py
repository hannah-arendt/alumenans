"""Tests of `alumenans.transcription.recognition`: the chunks, the joining
of their tables, and the reading of a recording with a stand-in for the
speech model."""

import unittest
from unittest.mock import patch

import numpy as np

from alumenans.models import Model, Speech
from alumenans.transcription import decoding
from alumenans.transcription.recognition import joined, plan_chunks, recognize

# A frame is 40 ms, so a chunk of 20 seconds is 500 frames.
GRID = dict(chunk=500, overlap=100, padding=0, shortest=4)


class ChunkTests(unittest.TestCase):
    def test_the_chunks_begin_on_a_fixed_grid_and_overlap(self):
        self.assertEqual(plan_chunks(1300, [(0, 1300)], **GRID), [(0, 500), (400, 900), (800, 1300)])

    def test_the_cutting_does_not_look_at_pauses(self):
        self.assertEqual(
            plan_chunks(1300, [(0, 450), (470, 1300)], **GRID),
            plan_chunks(1300, [(0, 1300)], **GRID),
        )

    def test_the_last_chunk_ends_where_the_speech_ends_and_is_as_long_as_the_others(self):
        self.assertEqual(plan_chunks(2000, [(0, 1000)], **GRID), [(0, 500), (400, 900), (500, 1000)])

    def test_silence_before_the_first_speech_and_after_the_last_is_left_out(self):
        chunks = plan_chunks(3000, [(1000, 1200), (1900, 2100)], chunk=500, overlap=100, padding=10, shortest=4)

        self.assertEqual(chunks, [(990, 1490), (1390, 1890), (1610, 2110)])

    def test_a_short_recording_is_one_chunk(self):
        self.assertEqual(plan_chunks(300, [(20.5, 250.2)], **GRID), [(20, 251)])
        self.assertEqual(plan_chunks(500, [(0, 500)], **GRID), [(0, 500)])

    def test_a_recording_without_speech_has_no_chunks(self):
        self.assertEqual(plan_chunks(750, [], **GRID), [])
        self.assertEqual(plan_chunks(750, [(100, 102)], **GRID), [])


PIECES = {0: "<blk>", 1: " First", 2: " turn", 3: ".", 4: " Second", 5: " and", 6: " then", 7: ","}
# The piece that is said at some frames of the recording.
SAID = {25: 1, 75: 2, 100: 3, 300: 4, 350: 2, 375: 3, 430: 5, 460: 6, 480: 7, 700: 1, 860: 2, 1100: 3}


def table(low: int, high: int, said: dict[int, int] = SAID) -> np.ndarray:
    """Returns what the stand-in for the speech model gives for the frames
    of the recording from `low` to `high`."""

    rows = np.full((high - low, len(PIECES)), -20.0, dtype=np.float32)
    for frame in range(low, high):
        rows[frame - low, said.get(frame, 0)] = 0.0
    return rows


class JoinedTests(unittest.TestCase):
    def rows(self, chunks, frames: int) -> np.ndarray:
        return np.concatenate(list(joined(((low, table(low, high)) for low, high in chunks), frames, 0, 15)))

    def test_the_table_has_every_frame_of_the_recording_once(self):
        rows = self.rows([(100, 600), (500, 1000), (700, 1200)], 1500)

        self.assertEqual(len(rows), 1500)
        self.assertEqual(
            {frame: int(piece) for frame, piece in enumerate(rows.argmax(axis=1)) if piece},
            {frame: piece for frame, piece in SAID.items() if 100 <= frame < 1200},
        )

    def test_the_frames_outside_the_chunks_are_blank(self):
        rows = self.rows([(100, 600)], 700)

        self.assertTrue((rows[:100].argmax(axis=1) == 0).all())
        self.assertTrue((rows[:100, 0] == 0.0).all())
        self.assertTrue((rows[600:, 0] == 0.0).all())


class SpeechModel:
    """A stand-in for the speech model, with the parts of `onnx-asr` that
    recognition uses. It gives the table of a chunk, with a row for every
    40 ms. A sample of the recordings of these tests holds its own place
    in the recording, so the stand-in knows which frames it is given."""

    _vocab = PIECES
    _blank_idx = 0
    window_step = 0.01
    _subsampling_factor = 4

    def __init__(self):
        self.asr = self
        self.chunks: list[int] = []

    def _preprocessor(self, waveforms, lengths):
        self.chunks.append(int(lengths[0]))
        return waveforms, lengths

    def _encode(self, features, lengths):
        low = int(features[0, 0]) // 640
        frames = int(lengths[0]) // 640
        return table(low, low + frames)[None], np.asarray([frames])


class RecognizeTests(unittest.TestCase):
    def recognized(self, seconds: float, speech_ranges):
        model = SpeechModel()
        reported: list[float | None] = []
        with patch("alumenans.transcription.recognition.onnx_asr.load_model", return_value=model):
            made = recognize(
                np.arange(int(seconds * 16_000), dtype=np.float32),
                speech_ranges,
                Speech(Model("a-speech-model"), "a-speech-model"),
                lambda message, fraction: reported.append(fraction),
            )
        return model, made, reported

    def test_the_table_is_that_of_the_whole_recording(self):
        model, made, reported = self.recognized(19, [(0.0, 19.0)])

        self.assertEqual(model.chunks, [19 * 16_000])
        self.assertEqual((made.model, made.blank, made.frame_seconds, len(made)), ("a-speech-model", 0, 0.04, 475))
        self.assertEqual(made.pieces, tuple(PIECES.values()))
        words = decoding.words(made)
        self.assertEqual([word.text for word in words], ["First", "turn.", "Second", "turn.", "and", "then"])
        self.assertEqual([word.start for word in words], [1.0, 3.0, 12.0, 14.0, 430 * 0.04, 460 * 0.04])
        self.assertEqual(reported[-1], 1.0)

    def test_a_long_recording_is_read_chunk_by_chunk_and_every_word_comes_once(self):
        model, made, reported = self.recognized(50, [(0.0, 50.0)])

        self.assertEqual(model.chunks, [20 * 16_000] * 3)
        self.assertEqual(len(made), 1250)
        self.assertEqual(
            " ".join(word.text for word in decoding.words(made)),
            "First turn. Second turn. and then, First turn.",
        )
        self.assertEqual(reported, sorted(reported))

    def test_a_recording_that_does_not_end_on_a_frame_has_a_frame_for_its_end(self):
        model, made, _ = self.recognized(3.01, [(0.0, 3.01)])

        self.assertEqual(len(made), 76)

    def test_a_recording_without_speech_is_refused(self):
        from alumenans.transcription import TranscriptionError

        with self.assertRaises(TranscriptionError):
            self.recognized(5, [])


if __name__ == "__main__":
    unittest.main()
