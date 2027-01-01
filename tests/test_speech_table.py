"""Tests of `alumenans.document.speech_table`: what a table keeps of the
speech model's output, and its stored form."""

import math
import unittest

import numpy as np

from alumenans.document.speech_table import FLOOR, SpeechTable, from_json

PIECES = ("<blk>", " a", "b", ".")
BLANK = 0


def rows(*frames: dict[int, float]) -> np.ndarray:
    """Returns the output of a speech model for some frames. Each frame
    gives the probability of some pieces, and the other pieces are next
    to impossible there."""

    return np.asarray(
        [[math.log(frame.get(piece, 1e-9)) for piece in range(len(PIECES))] for frame in frames],
        dtype=np.float32,
    )


def table(*runs: np.ndarray) -> SpeechTable:
    return SpeechTable.of(runs, model="a-speech-model", pieces=PIECES, blank=BLANK, frame_seconds=0.04)


class KeptTests(unittest.TestCase):
    def test_a_frame_keeps_the_pieces_above_the_floor(self):
        made = table(rows({1: 0.7, 2: 0.2999, 3: 0.0001}))

        (frame,) = made.frames(0, 1)
        self.assertEqual(sorted(frame), [1, 2])
        self.assertLess(math.log(0.0001), FLOOR)

    def test_a_log_probability_is_kept_to_a_sixteen_bit_step(self):
        made = table(rows({1: 0.7, 2: 0.25, BLANK: 0.05}))

        (frame,) = made.frames(0, 1)
        for piece, probability in ((1, 0.7), (2, 0.25), (BLANK, 0.05)):
            self.assertAlmostEqual(frame[piece], math.log(probability), delta=-FLOOR / 65535)

    def test_a_frame_that_keeps_only_blank_keeps_nothing_and_is_read_as_blank(self):
        made = table(rows({BLANK: 0.98}, {1: 0.6, BLANK: 0.4}, {BLANK: 0.98}))

        self.assertEqual(made.counts.tolist(), [0, 2, 0])
        self.assertEqual(made.frames(0, 3)[0], {BLANK: 0.0})
        self.assertEqual(made.frames(0, 3)[2], {BLANK: 0.0})

    def test_the_runs_are_joined_in_order(self):
        made = table(rows({1: 0.9}), rows({BLANK: 0.9}, {2: 0.9}))

        self.assertEqual(len(made), 3)
        self.assertEqual([sorted(frame) for frame in made.frames(0, 3)], [[1], [BLANK], [2]])
        self.assertEqual([sorted(frame) for frame in made.frames(2, 3)], [[2]])

    def test_a_table_of_no_frames(self):
        made = table()

        self.assertEqual(len(made), 0)
        self.assertEqual(made.stretches(), [])

    def test_a_stretch_is_a_run_of_frames_between_two_that_are_surely_blank(self):
        made = table(rows({1: 0.9}, {2: 0.5, BLANK: 0.5}, {BLANK: 0.99}, {BLANK: 0.99}, {3: 0.9}))

        self.assertEqual(made.stretches(), [(0, 2), (4, 5)])


class StoredFormTests(unittest.TestCase):
    made = table(rows({1: 0.7, 2: 0.3}, {BLANK: 0.99}, {3: 0.6, BLANK: 0.4}))

    def assertSameTable(self, other: SpeechTable):
        self.assertEqual(
            (other.model, other.pieces, other.blank, other.frame_seconds, other.floor),
            ("a-speech-model", PIECES, BLANK, 0.04, FLOOR),
        )
        self.assertEqual(other.frames(0, len(other)), self.made.frames(0, len(self.made)))

    def test_the_content_gives_the_same_table_back(self):
        again = SpeechTable.from_content("a-speech-model", PIECES, BLANK, 0.04, FLOOR, 3, self.made.content())

        self.assertSameTable(again)

    def test_the_table_travels_as_json(self):
        self.assertSameTable(from_json(self.made.as_json()))

    def test_content_that_is_not_a_table_of_that_length_is_refused(self):
        content = self.made.content()
        for frames in (2, 4, -1):
            with self.assertRaises(ValueError):
                SpeechTable.from_content("a-speech-model", PIECES, BLANK, 0.04, FLOOR, frames, content)
        with self.assertRaises(ValueError):
            SpeechTable.from_content("a-speech-model", PIECES, BLANK, 0.04, FLOOR, 3, b"not compressed")

    def test_a_table_that_names_a_piece_outside_the_list_is_refused(self):
        with self.assertRaises(ValueError):
            SpeechTable.from_content("a-speech-model", PIECES[:2], BLANK, 0.04, FLOOR, 3, self.made.content())

    def test_json_that_is_not_a_table_is_refused(self):
        for data in ({}, {**self.made.as_json(), "content": "not base64!"}, {**self.made.as_json(), "frames": "many"}):
            with self.assertRaises(ValueError):
                from_json(data)


if __name__ == "__main__":
    unittest.main()
