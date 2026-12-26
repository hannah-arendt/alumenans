"""Tests of `alumenans.transcription.recognition`: the chunks, the joining of
their words, and the reading of a chunk from a stand-in for the speech model."""

import unittest
from unittest.mock import patch

import numpy as np

from alumenans.models import Model, Speech
from alumenans.transcription.decoding import TimedWord
from alumenans.transcription.recognition import AudioChunk, glue_chunk_words, plan_chunks, recognize


class ChunkTests(unittest.TestCase):
    def test_a_chunk_ends_at_a_pause_near_twenty_seconds(self):
        chunks = plan_chunks(41, [(0, 18), (18.8, 41)])

        self.assertEqual(len(chunks), 2)
        self.assertGreaterEqual(chunks[0].end, 18)
        self.assertLessEqual(chunks[0].end, 18.8)
        self.assertGreaterEqual(chunks[1].start, 18)
        self.assertLessEqual(chunks[1].start, 18.8)
        self.assertTrue(all(chunk.end - chunk.start <= 24 for chunk in chunks))

    def test_an_early_pause_is_passed_over_and_without_a_pause_the_chunks_overlap(self):
        paused = plan_chunks(35, [(0, 1), (2, 19), (19.8, 35)])
        continuous = plan_chunks(50, [(0, 50)])

        self.assertGreater(paused[0].end, 18)
        self.assertEqual(continuous[0], AudioChunk(0, 20))
        self.assertLess(continuous[1].start, continuous[0].end)
        self.assertTrue(all(chunk.end - chunk.start <= 24 for chunk in continuous))

    def test_a_recording_without_speech_has_no_chunks(self):
        self.assertEqual(plan_chunks(30, []), [])


def heard(start: float, text: str) -> list[TimedWord]:
    """The words of a chunk as the model times them: two a second."""

    return [TimedWord(start + place / 2, start + place / 2 + 0.4, word) for place, word in enumerate(text.split())]


class GluingTests(unittest.TestCase):
    """Two chunks that overlap from 18.8 s to 20 s."""

    chunks = [AudioChunk(0, 20), AudioChunk(18.8, 40)]

    def glued(self, earlier: list[TimedWord], later: list[TimedWord]) -> str:
        return " ".join(word.text for word in glue_chunk_words(self.chunks, [earlier, later]))

    def test_chunks_that_meet_at_a_pause_keep_all_their_words(self):
        words = glue_chunk_words(
            [AudioChunk(0, 20), AudioChunk(20.5, 40)],
            [heard(18, "я живу в Казани."), heard(20.5, "Давно живу.")],
        )
        self.assertEqual(" ".join(word.text for word in words), "я живу в Казани. Давно живу.")

    def test_an_overlap_is_cut_at_a_word_both_chunks_wrote(self):
        # The later chunk hears the same words 0.2 s later, with the first
        # one cut: by time alone "в" would be kept from both.
        self.assertEqual(
            self.glued(
                heard(17.5, "и я живу в Казани, давно, уже дес.."),
                heard(18.7, "...ву в Казани, давно, уже десять лет."),
            ),
            "и я живу в Казани, давно, уже десять лет.",
        )

    def test_the_same_word_far_apart_in_time_is_not_the_same_place(self):
        self.assertEqual(self.glued(heard(17.9, "и так и"), heard(19.6, "и нет")), "и так и и нет")

    def test_without_a_common_word_each_chunk_keeps_its_side_of_the_middle(self):
        self.assertEqual(
            self.glued(heard(18.0, "мы были там"), heard(19.5, "очень давно")),
            "мы были там очень давно",
        )

    def test_a_fragment_at_the_edge_is_not_kept(self):
        self.assertEqual(
            self.glued(heard(17.0, "разнонаправленные изменения."), heard(19.5, "...нения с целью")),
            "разнонаправленные изменения. с целью",
        )
        self.assertEqual(
            self.glued(heard(18.5, "они вкладыва.."), heard(19.6, "деньги туда")),
            "они деньги туда",
        )

    def test_a_chunk_without_words_changes_nothing(self):
        self.assertEqual(self.glued(heard(17.5, "вот и всё"), []), "вот и всё")
        self.assertEqual(self.glued([], heard(19.5, "вот и всё")), "вот и всё")


class SpeechModel:
    """A stand-in for the speech model, with the parts of `onnx-asr` that
    recognition uses: the table of a chunk, one row for every 40 ms."""

    _vocab = {0: "<blk>", 1: " Первая", 2: " реплика", 3: ".", 4: " Вторая", 5: " а", 6: " и", 7: ","}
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
        frames = int(lengths[0]) // 640
        table = np.full((1, frames, len(self._vocab)), -20.0, dtype=np.float32)
        said = {25: 1, 75: 2, 100: 3, 300: 4, 350: 2, 375: 3}
        for frame in range(frames):
            table[0, frame, said.get(frame, 0)] = 0.0
        return table, np.asarray([frames])


class RecognizeTests(unittest.TestCase):
    def recognized(self, seconds: int, speech_ranges):
        model = SpeechModel()
        reported: list[float | None] = []
        with patch("alumenans.transcription.recognition.onnx_asr.load_model", return_value=model):
            words = recognize(
                np.zeros(seconds * 16_000, dtype=np.float32),
                speech_ranges,
                Speech(Model("a-speech-model"), "a-speech-model"),
                lambda message, fraction: reported.append(fraction),
            )
        return model, words, reported

    def test_the_words_come_with_their_time_in_the_recording(self):
        model, words, reported = self.recognized(23, [(0.0, 23.0)])

        self.assertEqual(model.chunks, [23 * 16_000])
        self.assertEqual([word.text for word in words], ["Первая", "реплика.", "Вторая", "реплика."])
        self.assertEqual([word.start for word in words], [1.0, 3.0, 12.0, 14.0])
        self.assertEqual(reported[-1], 1.0)

    def test_a_long_recording_is_read_chunk_by_chunk(self):
        model, words, reported = self.recognized(50, [(0.0, 50.0)])

        self.assertGreater(len(model.chunks), 1)
        self.assertTrue(all(chunk <= 24 * 16_000 for chunk in model.chunks))
        self.assertEqual(reported, sorted(reported))


if __name__ == "__main__":
    unittest.main()
