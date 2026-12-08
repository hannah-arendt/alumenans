"""From the speech model's table to words, on tables written by hand."""

import math
import unittest

import numpy as np

from alumenans.transcription.decoding import recognized_words, wording

BLANK = 0
VOCABULARY = {
    0: "<blk>",
    1: " при",
    2: "вет",
    3: ",",
    4: " При",
    5: " мир",
    6: " пир",
    7: "ы",
    8: " ",
    9: " —",
}


def table(*frames: dict[int, float]) -> np.ndarray:
    """A table from, for each frame, the probability of some pieces; the
    other pieces are next to impossible there."""

    return np.asarray(
        [[math.log(frame.get(piece, 1e-9)) for piece in VOCABULARY] for frame in frames],
        dtype=np.float32,
    )


def words(*frames: dict[int, float], start: float = 10.0, end: float = 12.0):
    return recognized_words(table(*frames), VOCABULARY, BLANK, frame_seconds=0.04, chunk_start=start, chunk_end=end)


SURE = 0.999


class WordsTests(unittest.TestCase):
    def test_pieces_become_words_with_their_time_in_the_recording(self):
        found = words(
            {1: SURE}, {1: SURE}, {2: SURE}, {3: SURE}, {BLANK: SURE},
            {BLANK: SURE}, {5: SURE}, {BLANK: SURE},
        )
        self.assertEqual([word.text for word in found], ["привет,", "мир"])
        # A frame is 40 ms. A word lasts until the next one begins.
        self.assertEqual((found[0].start, round(found[0].end, 2)), (10.0, 10.24))
        self.assertEqual((round(found[1].start, 2), round(found[1].end, 2)), (10.24, 10.36))

    def test_a_piece_held_and_a_piece_said_twice(self):
        # The same piece over neighbouring frames is one piece; after a
        # blank it is the piece again.
        found = words({5: SURE}, {7: SURE}, {7: SURE}, {BLANK: SURE}, {7: SURE})
        self.assertEqual([word.text for word in found], ["мирыы"])

    def test_a_space_alone_ends_a_word(self):
        found = words({1: SURE}, {8: SURE}, {2: SURE})
        self.assertEqual([word.text for word in found], ["при", "вет"])

    def test_no_word_reaches_past_the_end_of_the_chunk(self):
        found = words({BLANK: SURE}, {5: SURE}, start=3.0, end=3.06)
        self.assertEqual((found[0].start, found[0].end), (3.04, 3.08))

    def test_a_silent_chunk_has_no_words(self):
        self.assertEqual(words({BLANK: SURE}, {BLANK: SURE}), [])


class ConfidenceTests(unittest.TestCase):
    def test_it_is_the_probability_of_the_least_certain_piece(self):
        (word,) = words({1: 0.9}, {2: 0.6}, {BLANK: SURE})
        self.assertAlmostEqual(word.confidence, 0.6, places=3)

    def test_a_piece_counts_at_the_frame_where_the_model_was_surest(self):
        (word,) = words({1: 0.9}, {2: 0.6}, {2: 0.95}, {2: 0.7})
        self.assertAlmostEqual(word.confidence, 0.9, places=3)

    def test_doubt_about_a_mark_is_not_doubt_about_the_word(self):
        (word,) = words({1: 0.9}, {2: 0.9}, {3: 0.3, BLANK: 0.6})
        self.assertEqual(word.text, "привет")
        (word,) = words({1: 0.9}, {2: 0.9}, {3: 0.5, BLANK: 0.4})
        self.assertEqual(word.text, "привет,")
        self.assertAlmostEqual(word.confidence, 0.9, places=3)

    def test_doubt_about_a_capital_is_not_doubt_about_the_word(self):
        (word,) = words({4: 0.5, 1: 0.45}, {2: 0.9})
        self.assertEqual(word.text, "Привет")
        self.assertAlmostEqual(word.confidence, 0.9, places=3)

    def test_a_word_without_letters_has_none(self):
        (dash, word) = words({9: 0.6}, {5: SURE})
        self.assertEqual(dash.text, "—")
        self.assertIsNone(dash.confidence)
        self.assertIsNotNone(word.confidence)


class AlternativesTests(unittest.TestCase):
    def test_a_sure_word_has_none(self):
        (word,) = words({5: SURE}, {BLANK: SURE})
        self.assertEqual(word.alternatives, ())

    def test_another_wording_comes_with_its_probability_relative_to_the_written_one(self):
        (word,) = words({5: 0.6, 6: 0.3}, {BLANK: SURE})
        self.assertEqual(word.text, "мир")
        self.assertEqual(word.alternatives, (("пир", 0.5),))

    def test_wordings_that_differ_only_in_case_or_marks_are_one(self):
        # "При" or "при", with or without a comma: all the wording "привет".
        (word,) = words({4: 0.5, 1: 0.45}, {2: 0.9}, {3: 0.5, BLANK: 0.4})
        self.assertEqual([other for other, _ in word.alternatives], [])

    def test_an_alternative_is_spelled_as_the_model_would_most_probably_write_it(self):
        (word,) = words({5: 0.6, 4: 0.25, 1: 0.05}, {BLANK: 0.5, 2: 0.4}, {BLANK: 0.6, 3: 0.3})
        self.assertEqual(word.text, "мир")
        # With the capital, which is more probable; without the comma.
        spellings = [other for other, _ in word.alternatives]
        self.assertIn("Привет", spellings)
        self.assertNotIn("привет", spellings)
        self.assertNotIn("Привет,", spellings)

    def test_an_alternative_may_be_several_words(self):
        (word,) = words({5: SURE}, {7: 0.5, 6: 0.4}, {BLANK: SURE})
        self.assertEqual(word.text, "миры")
        self.assertEqual(word.alternatives[0], ("мир пир", 0.8))

    def test_they_come_most_probable_first_and_a_remote_one_is_not_kept(self):
        (word,) = words({5: 0.6, 6: 0.2, 1: 0.1, 7: 0.004}, {BLANK: SURE})
        self.assertEqual([other for other, _ in word.alternatives], ["пир", "при"])

    def test_a_wording_is_its_words_without_case_and_edge_marks(self):
        self.assertEqual(wording(" «Привет», — мир!"), ("привет", "мир"))
        self.assertEqual(wording("кое-что"), ("кое-что",))


if __name__ == "__main__":
    unittest.main()
