"""From the speech model's table to words, on tables written by hand."""

import math
import unittest
from unittest.mock import patch

import numpy as np

from alumenans.document.speech_table import SpeechTable
from alumenans.transcription import decoding
from alumenans.transcription.decoding import other_wordings, words

BLANK = 0
PIECES = ("<blk>", " hel", "lo", ",", " Hel", " world", " word", "s", " ", " —", "-")
SURE = 0.999


def table(*frames: dict[int, float]) -> SpeechTable:
    """Returns a table from, for each frame, the probability of some
    pieces. The other pieces are next to impossible there."""

    rows = np.asarray(
        [[math.log(frame.get(piece, 1e-9)) for piece in range(len(PIECES))] for frame in frames],
        dtype=np.float32,
    )
    return SpeechTable.of([rows], model="a-speech-model", pieces=PIECES, blank=BLANK, frame_seconds=0.04)


def texts(*frames: dict[int, float]) -> list[str]:
    return [word.text for word in words(table(*frames))]


class WordsTests(unittest.TestCase):
    def test_pieces_become_words_with_their_time_in_the_recording(self):
        found = words(
            table(
                {BLANK: SURE}, {1: SURE}, {1: SURE}, {2: SURE}, {3: SURE}, {BLANK: SURE},
                {BLANK: SURE}, {5: SURE}, {BLANK: SURE}, {BLANK: SURE}, {BLANK: SURE}, {BLANK: SURE},
            )
        )
        self.assertEqual([word.text for word in found], ["hello,", "world"])
        # A frame is 40 ms. A word lasts until the next one begins, and the
        # last word a little past its last piece.
        self.assertEqual((found[0].start, found[0].end), (1 * 0.04, 7 * 0.04))
        self.assertEqual((found[1].start, found[1].end), (7 * 0.04, 10 * 0.04))

    def test_a_piece_held_and_a_piece_said_twice(self):
        # The same piece over neighboring frames is one piece. After a
        # blank it is the piece again.
        self.assertEqual(texts({5: SURE}, {7: SURE}, {7: SURE}, {BLANK: SURE}, {7: SURE}), ["worldss"])

    def test_a_space_alone_ends_a_word(self):
        self.assertEqual(texts({1: SURE}, {8: SURE}, {2: SURE}), ["hel", "lo"])

    def test_no_word_reaches_past_the_end_of_the_table(self):
        (word,) = words(table({BLANK: SURE}, {5: SURE}))
        self.assertEqual((word.start, word.end), (0.04, 0.08))

    def test_a_silent_table_has_no_words(self):
        self.assertEqual(texts({BLANK: SURE}, {BLANK: SURE}), [])

    def test_the_text_counts_every_way_of_writing_it(self):
        # Blank is the most probable piece of both frames, but "s" can be
        # written in three ways: in the first frame, in the second, or held
        # over both. Together they are more probable than two blanks.
        self.assertEqual(texts({BLANK: 0.6, 7: 0.4}, {BLANK: 0.6, 7: 0.4}), ["s"])

    def test_the_text_is_the_most_probable_wording_whatever_its_case(self):
        # " word" is the most probable piece of the first frame, but
        # " Hel" and " hel" say the same thing and are more probable together.
        self.assertEqual(texts({6: 0.4, 4: 0.32, 1: 0.28}, {2: SURE}), ["Hello"])

    def test_a_wording_is_written_in_its_most_probable_spelling(self):
        self.assertEqual(texts({1: 0.9}, {2: 0.9}, {3: 0.3, BLANK: 0.6}), ["hello"])
        self.assertEqual(texts({1: 0.9}, {2: 0.9}, {3: 0.5, BLANK: 0.4}), ["hello,"])

    def test_stretches_are_read_one_by_one(self):
        found = words(table({1: 0.9}, {2: 0.9}, {BLANK: SURE}, {BLANK: SURE}, {5: 0.6, 6: 0.4}))
        self.assertEqual([(word.text, word.start) for word in found], [("hello", 0.0), ("world", 4 * 0.04)])


class ConfidenceTests(unittest.TestCase):
    def confidence(self, *frames: dict[int, float]) -> float | None:
        (word,) = words(table(*frames))
        return word.confidence

    def test_it_is_the_probability_of_the_least_certain_piece(self):
        self.assertAlmostEqual(self.confidence({1: 0.9}, {2: 0.6}, {BLANK: SURE}), 0.6, places=3)

    def test_a_piece_counts_at_the_frame_where_the_model_was_surest(self):
        self.assertAlmostEqual(self.confidence({1: 0.9}, {2: 0.6}, {2: 0.95}, {2: 0.7}), 0.9, places=3)

    def test_doubt_about_a_mark_is_not_doubt_about_the_word(self):
        self.assertAlmostEqual(self.confidence({1: 0.9}, {2: 0.9}, {3: 0.5, BLANK: 0.4}), 0.9, places=3)

    def test_doubt_about_a_capital_is_not_doubt_about_the_word(self):
        (word,) = words(table({4: 0.5, 1: 0.45}, {2: 0.9}))
        self.assertEqual(word.text, "Hello")
        self.assertAlmostEqual(word.confidence, 0.9, places=3)

    def test_a_word_without_letters_has_none(self):
        (dash, word) = words(table({9: 0.6}, {5: SURE}))
        self.assertEqual(dash.text, "—")
        self.assertIsNone(dash.confidence)
        self.assertIsNotNone(word.confidence)


class OtherWordingsTests(unittest.TestCase):
    def others(self, written: str, *frames: dict[int, float]):
        """The other wordings of some frames, each as its spelling and
        its probability relative to the written wording."""

        found = other_wordings(table(*frames), 0.0, len(frames) * 0.04, written)
        return tuple((other.spelled, other.share) for other in found)

    def test_a_sure_word_has_none(self):
        self.assertEqual(self.others("world", {5: SURE}, {BLANK: SURE}), ())

    def test_another_wording_comes_with_its_probability_relative_to_the_written_one(self):
        self.assertEqual(self.others("world", {5: 0.6, 6: 0.3}, {BLANK: SURE}), (("word", 0.5),))

    def test_wordings_that_differ_only_in_case_or_marks_are_one(self):
        # " Hel" or " hel", with or without a comma: all the wording "hello".
        self.assertEqual(self.others("Hello,", {4: 0.5, 1: 0.45}, {2: 0.9}, {3: 0.5, BLANK: 0.4}), ())

    def test_wordings_that_differ_only_in_a_hyphen_at_the_edge_of_a_word_are_one(self):
        # "world-" counts toward "world" and "word-" toward "word".
        self.assertEqual(self.others("world", {5: 0.6, 6: 0.3}, {10: 0.5, BLANK: 0.5}), (("word", 0.5),))

    def test_the_written_text_may_have_other_case_and_marks_than_the_model_wrote(self):
        self.assertEqual(self.others("«WORLD»!", {5: 0.6, 6: 0.3}, {BLANK: SURE}), (("word", 0.5),))

    def test_a_wording_says_its_text_without_case_before_it_is_spelled(self):
        found = other_wordings(table({4: 0.6, 1: 0.3}, {2: SURE}, {5: SURE}), 0.0, 0.12, "hello word")
        self.assertEqual([(other.text, other.spelled) for other in found], [("hello world", "Hello world")])

    def test_the_search_for_other_wordings_is_wider_than_the_search_for_the_text(self):
        self.assertGreater(decoding.OTHER_WORDINGS_WIDTH, decoding.BEAM_WIDTH)
        with patch.object(decoding, "_search", wraps=decoding._search) as search:
            other_wordings(table({5: 0.6, 6: 0.3}, {BLANK: SURE}), 0.0, 0.08, "world")
        # One search, and none for a spelling that nobody asked for.
        self.assertEqual([call.args[4] for call in search.call_args_list], [decoding.OTHER_WORDINGS_WIDTH])

    def test_a_wording_is_spelled_as_the_model_would_most_probably_write_it(self):
        found = self.others("world", {5: 0.6, 4: 0.25, 1: 0.05}, {BLANK: 0.5, 2: 0.4}, {BLANK: 0.6, 3: 0.3})
        # With the capital, which is more probable, and without the comma.
        spellings = [other for other, _ in found]
        self.assertIn("Hello", spellings)
        self.assertNotIn("hello", spellings)
        self.assertNotIn("Hello,", spellings)

    def test_a_wording_may_be_several_words(self):
        found = self.others("worlds", {5: SURE}, {7: 0.5, 6: 0.4}, {BLANK: SURE})
        self.assertEqual(found[0], ("world word", 0.8))

    def test_they_come_most_probable_first_and_a_remote_one_is_left_out(self):
        found = self.others("world", {5: 0.6, 6: 0.2, 1: 0.1, 7: 0.004}, {BLANK: SURE})
        self.assertEqual([other for other, _ in found], ["word", "hel"])

    def test_without_the_written_wording_they_are_relative_to_the_most_probable(self):
        self.assertEqual(self.others("typed", {5: 0.6, 6: 0.3}, {BLANK: SURE}), (("world", 1.0), ("word", 0.5)))

    def test_only_the_frames_of_the_word_are_read(self):
        made = table({5: 0.6, 6: 0.3}, {BLANK: SURE}, {BLANK: SURE}, {1: 0.7, 4: 0.2, 6: 0.1}, {2: SURE})
        first, second = words(made)
        self.assertEqual((first.text, second.text), ("world", "hello"))

        def others(word):
            return [(other.spelled, other.share) for other in other_wordings(made, word.start, word.end, word.text)]

        self.assertEqual(others(first), [("word", 0.5)])
        self.assertEqual(others(second), [("wordlo", 0.1111)])


if __name__ == "__main__":
    unittest.main()
