"""Tests of `alumenans.transcription.diarization`. The voice model is
replaced by a stand-in."""

import unittest
from unittest.mock import patch

import numpy as np

from alumenans.i18n import t
from alumenans.transcription import TranscriptionError
from alumenans.transcription import diarization
from alumenans.transcription.decoding import TimedWord
from alumenans.transcription.diarization import assign_speakers, diarize, numbered_from_one, viterbi_path


def voice(*coordinates):
    """Makes a voice embedding: a vector of length 1."""

    vector = np.asarray(coordinates, dtype=np.float32)
    return vector / np.linalg.norm(vector)


ONE_VOICE = voice(1, 0, 0)
ANOTHER_VOICE = voice(0, 1, 0)
# Between the two voices, and a little nearer to the second one.
UNCLEAR = voice(0.65, 0.76, 0)


class ViterbiTests(unittest.TestCase):
    """A long monologue must not be split in the middle, and a short
    remark in another voice must still get through. The cost of a change
    of speaker gives both."""

    @staticmethod
    def changes(path):
        return sum(1 for left, right in zip(path, path[1:]) if left != right)

    def path(self, scores, cost=1.6):
        return viterbi_path(scores, [cost] * (len(scores) - 1))

    def test_one_word_that_resembles_the_other_voice_does_not_split_a_monologue(self):
        scores = [[2.0, 0.0]] * 8 + [[0.0, 1.2]] + [[2.0, 0.0]] * 8
        self.assertEqual(set(self.path(scores)), {0})

    def test_a_short_remark_gets_through(self):
        scores = [[2.0, 0.0]] * 8 + [[0.0, 2.5]] * 3 + [[2.0, 0.0]] * 8
        path = self.path(scores)
        self.assertEqual(path[8:11], [1, 1, 1])
        self.assertEqual(self.changes(path), 2)

    def test_the_cost_decides_how_easily_the_speaker_changes(self):
        scores = [[2.0, 0.0]] * 6 + [[0.0, 2.0]] * 2 + [[2.0, 0.0]] * 6
        self.assertEqual(self.changes(self.path(scores, cost=0.2)), 2)
        self.assertEqual(self.changes(self.path(scores, cost=9.0)), 0)

    def test_the_speaker_changes_where_a_change_costs_least(self):
        # Two words in the middle resemble both speakers equally.
        scores = [[2.0, 0.0]] * 3 + [[1.0, 1.0]] * 2 + [[0.0, 2.0]] * 3
        for cheap in (2, 3, 4):
            costs = [4.0] * 7
            costs[cheap] = 1.0
            self.assertEqual(viterbi_path(scores, costs), [0] * (cheap + 1) + [1] * (7 - cheap))

    def test_one_speaker_says_every_word(self):
        self.assertEqual(self.path([[1.0], [1.0], [1.0]]), [0, 0, 0])

    def test_no_words_give_no_path(self):
        self.assertEqual(viterbi_path([], []), [])

    def test_the_path_has_a_speaker_for_every_word(self):
        self.assertEqual(len(self.path([[1.0, 0.5]] * 17)), 17)


class AssignSpeakersTests(unittest.TestCase):
    @staticmethod
    def assigned(embeddings, speaker_count=2):
        return numbered_from_one(assign_speakers(embeddings, [4.0] * (len(embeddings) - 1), speaker_count))

    def test_the_words_of_two_voices_get_two_speakers(self):
        embeddings = [ONE_VOICE] * 6 + [ANOTHER_VOICE] * 4 + [ONE_VOICE] * 5

        self.assertEqual(self.assigned(embeddings), [1] * 6 + [2] * 4 + [1] * 5)

    def test_one_unclear_word_does_not_split_a_monologue(self):
        embeddings = [ONE_VOICE] * 5 + [UNCLEAR] + [ONE_VOICE] * 5 + [ANOTHER_VOICE] * 5

        self.assertEqual(self.assigned(embeddings), [1] * 11 + [2] * 5)

    def test_a_word_without_an_embedding_gets_the_speaker_of_the_words_around_it(self):
        embeddings = [ONE_VOICE, ONE_VOICE, None, ONE_VOICE, ANOTHER_VOICE, None, ANOTHER_VOICE]

        self.assertEqual(self.assigned(embeddings), [1, 1, 1, 1, 2, 2, 2])

    def test_three_voices_get_three_speakers(self):
        third = voice(0, 0, 1)
        embeddings = [ONE_VOICE] * 4 + [ANOTHER_VOICE] * 4 + [third] * 4 + [ANOTHER_VOICE] * 4

        self.assertEqual(self.assigned(embeddings, 3), [1] * 4 + [2] * 4 + [3] * 4 + [2] * 4)

    def test_the_start_whose_words_resemble_their_speakers_most_wins(self):
        embeddings = [ONE_VOICE] * 6 + [ANOTHER_VOICE] * 4
        start = diarization._start

        def misled_at_first(known, speaker_count, number):
            # From these two embeddings the search gives every word to one speaker.
            return np.stack([voice(0, 0, 1), voice(0, 0, -1)]) if number == 0 else start(known, speaker_count, number)

        with patch("alumenans.transcription.diarization._start", side_effect=misled_at_first):
            self.assertEqual(self.assigned(embeddings), [1] * 6 + [2] * 4)

    def test_fewer_words_with_an_embedding_than_speakers_are_refused(self):
        with self.assertRaises(TranscriptionError) as refused:
            self.assigned([ONE_VOICE, None, None])
        self.assertEqual(str(refused.exception), t("transcription.too_little_speech"))

    def test_one_voice_is_not_sorted_into_two_speakers(self):
        with self.assertRaises(TranscriptionError) as refused:
            self.assigned([ONE_VOICE] * 8)
        self.assertEqual(str(refused.exception), t("transcription.speakers_unreliable"))

    def test_speakers_are_numbered_in_the_order_in_which_they_appear(self):
        self.assertEqual(numbered_from_one([8, 3, 8, 0]), [1, 2, 1, 3])


def spoken(text, start=0.0, step=0.5):
    """Makes the words of a text, one every half second."""

    return [
        TimedWord(start + index * step, start + (index + 1) * step, word) for index, word in enumerate(text.split())
    ]


@patch("alumenans.transcription.diarization._embedding")
@patch("alumenans.transcription.diarization._extractor")
class DiarizeTests(unittest.TestCase):
    samples = np.zeros(160_000, dtype=np.float32)

    def diarized(self, words, speakers: int = 2):
        self.reported: list[float | None] = []
        return diarize(self.samples, words, speakers, lambda message, fraction: self.reported.append(fraction))

    def test_every_word_gets_a_speaker_and_the_first_to_speak_is_speaker_one(self, extractor, embedding):
        embedding.side_effect = [ANOTHER_VOICE] * 5 + [ONE_VOICE] * 3

        speakers = self.diarized(spoken("Where did you grow up? In a village."))

        self.assertEqual(speakers, [1, 1, 1, 1, 1, 2, 2, 2])
        self.assertEqual(embedding.call_count, 8)
        self.assertEqual(self.reported[-1], 1.0)

    def test_the_embedding_of_a_word_is_of_a_window_around_its_beginning(self, extractor, embedding):
        embedding.side_effect = [ONE_VOICE, ONE_VOICE, ANOTHER_VOICE, ANOTHER_VOICE]
        words = [
            # The window does not begin before the recording.
            TimedWord(0.0, 0.2, "Yes."),
            TimedWord(2.0, 2.2, "Well."),
            # A word that is followed by a pause lasts until the next word.
            TimedWord(4.0, 7.0, "Right."),
            # The window does not end after the recording.
            TimedWord(9.8, 10.0, "Fine."),
        ]

        self.diarized(words)

        windows = [call.args[2:] for call in embedding.call_args_list]
        for window, expected in zip(windows, [(0.0, 1.0), (1.6, 2.6), (3.7, 4.7), (9.0, 10.0)]):
            np.testing.assert_allclose(window, expected)

    def test_an_unclear_word_goes_to_the_side_of_the_end_of_its_sentence(self, extractor, embedding):
        voices = [ONE_VOICE] * 3 + [UNCLEAR] + [ANOTHER_VOICE] * 3

        embedding.side_effect = list(voices)
        self.assertEqual(self.diarized(spoken("Did you see him? Yes I did.")), [1, 1, 1, 1, 2, 2, 2])
        embedding.side_effect = list(voices)
        self.assertEqual(self.diarized(spoken("Did you see? No I did not.")), [1, 1, 1, 2, 2, 2, 2])

    def test_one_speaker_says_every_word_and_no_model_is_loaded(self, extractor, embedding):
        self.assertEqual(self.diarized(spoken("One person talks."), speakers=1), [1, 1, 1])
        extractor.assert_not_called()


if __name__ == "__main__":
    unittest.main()
