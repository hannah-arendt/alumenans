"""Tests of `alumenans.transcription.diarization`. The voice model and the
clustering are replaced by stand-ins."""

import unittest
from unittest.mock import patch

import numpy as np

from alumenans.transcription.diarization import (
    DiarizedSpan,
    diarize,
    numbered_from_one,
    spans_of,
    viterbi_path,
)


class ViterbiTests(unittest.TestCase):
    """A long monologue must not be split in the middle, and a short
    remark in another voice must still get through. One penalty for a
    change of speaker gives both."""

    @staticmethod
    def changes(path):
        return sum(1 for left, right in zip(path, path[1:]) if left != right)

    def test_one_window_that_resembles_the_other_voice_does_not_split_a_monologue(self):
        scores = [[2.0, 0.0]] * 8 + [[0.0, 1.2]] + [[2.0, 0.0]] * 8
        self.assertEqual(set(viterbi_path(scores)), {0})

    def test_a_short_remark_gets_through(self):
        scores = [[2.0, 0.0]] * 8 + [[0.0, 2.5]] * 3 + [[2.0, 0.0]] * 8
        path = viterbi_path(scores)
        self.assertEqual(path[8:11], [1, 1, 1])
        self.assertEqual(self.changes(path), 2)

    def test_the_penalty_decides_how_easily_the_speaker_changes(self):
        scores = [[2.0, 0.0]] * 6 + [[0.0, 2.0]] * 2 + [[2.0, 0.0]] * 6
        self.assertEqual(self.changes(viterbi_path(scores, switch_penalty=0.2)), 2)
        self.assertEqual(self.changes(viterbi_path(scores, switch_penalty=9.0)), 0)

    def test_speakers_who_take_clear_turns_keep_them(self):
        scores = [[3.0, 0.0]] * 5 + [[0.0, 3.0]] * 5 + [[3.0, 0.0]] * 5
        self.assertEqual(self.changes(viterbi_path(scores)), 2)

    def test_one_voice_is_the_speaker_of_every_window(self):
        self.assertEqual(viterbi_path([[1.0], [1.0], [1.0]]), [0, 0, 0])

    def test_no_windows_give_no_path(self):
        self.assertEqual(viterbi_path([]), [])

    def test_the_path_has_a_speaker_for_every_window(self):
        self.assertEqual(len(viterbi_path([[1.0, 0.5]] * 17)), 17)


class SpansTests(unittest.TestCase):
    @staticmethod
    def windows(count, hop=0.5, length=1.5):
        return [(index * hop, index * hop + length) for index in range(count)]

    def test_neighbouring_windows_of_one_speaker_become_one_span(self):
        spans = spans_of(self.windows(6), [1, 1, 1, 2, 2, 2])
        self.assertEqual([span.speaker for span in spans], [1, 2])

    def test_a_span_ends_where_the_next_begins_between_the_windows(self):
        first, second = spans_of(self.windows(4), [1, 1, 2, 2])
        self.assertEqual(first.end, second.start)
        self.assertEqual(first.end, 1.5)

    def test_the_spans_cover_everything_from_the_first_window_to_the_last(self):
        spans = spans_of([(0.0, 1.5), (0.5, 2.0), (30.0, 31.5)], [1, 1, 1])
        self.assertEqual(spans, [DiarizedSpan(0.0, 31.5, 1)])

    def test_speakers_are_numbered_in_the_order_in_which_they_appear(self):
        self.assertEqual(numbered_from_one([8, 3, 8, 0]), [1, 2, 1, 3])


def by_first_coordinate(vectors, speaker_count):
    """Stands in for the clustering: two voices, told apart by the first
    coordinate of their embeddings."""

    return [0 if float(vector[0]) > 0.5 else 1 for vector in vectors]


@patch("alumenans.transcription.diarization._clustered", side_effect=by_first_coordinate)
@patch("alumenans.transcription.diarization._embedding")
@patch("alumenans.transcription.diarization._extractor")
class DiarizeTests(unittest.TestCase):
    """Ten seconds of speech, which is twenty windows."""

    samples = np.zeros(160_000, dtype=np.float32)
    one_voice = np.asarray([1.0, 0.0], dtype=np.float32)
    another_voice = np.asarray([0.0, 1.0], dtype=np.float32)

    def diarized(self, speakers: int = 2):
        self.reported: list[float | None] = []
        return diarize(self.samples, [(0.0, 10.0)], speakers, lambda message, fraction: self.reported.append(fraction))

    def test_one_change_of_voice_gives_two_spans(self, extractor, embedding, clustered):
        embedding.side_effect = [self.one_voice] * 15 + [self.another_voice] * 5

        spans = self.diarized()

        self.assertEqual(embedding.call_count, 20)
        self.assertEqual([span.speaker for span in spans], [1, 2])
        self.assertEqual(spans[0].end, spans[1].start)
        self.assertEqual(self.reported[-1], 1.0)

    def test_one_unclear_window_does_not_split_a_monologue(self, extractor, embedding, clustered):
        unclear = np.asarray([0.45, 0.55], dtype=np.float32)
        embedding.side_effect = [self.one_voice] * 9 + [unclear] + [self.one_voice] * 10

        self.assertEqual([span.speaker for span in self.diarized()], [1])

    def test_one_speaker_is_heard_throughout_and_no_model_is_loaded(self, extractor, embedding, clustered):
        self.assertEqual(self.diarized(speakers=1), [DiarizedSpan(0.0, 10.0, 1)])
        extractor.assert_not_called()


if __name__ == "__main__":
    unittest.main()
