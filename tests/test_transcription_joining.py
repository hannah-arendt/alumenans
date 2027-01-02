"""Tests of `alumenans.transcription.joining`: where the tables of two
chunks that overlap are joined."""

import math
import unittest

import numpy as np

from alumenans.transcription.joining import switch

BLANK = 0
WIDTH = 4
SURE = 0.98


def rows(length: int, said: dict[int, int]) -> np.ndarray:
    """Returns the rows of a table for `length` frames of an overlap.
    `said` gives the piece that is written at some frames, and every other
    frame is blank."""

    table = np.full((length, WIDTH), math.log((1 - SURE) / (WIDTH - 1)), dtype=np.float32)
    for frame in range(length):
        table[frame, said.get(frame, BLANK)] = math.log(SURE)
    return table


def written(earlier: np.ndarray, later: np.ndarray) -> list[int]:
    """Returns the pieces that the joined rows of an overlap write."""

    leave, enter = switch(earlier, later, BLANK, band=15)
    joined = [*earlier[:leave].argmax(axis=1), *[BLANK] * (enter - leave), *later[enter:].argmax(axis=1)]
    return [int(piece) for piece in joined if piece != BLANK]


class SwitchTests(unittest.TestCase):
    def test_two_tables_that_agree_switch_at_one_frame_past_the_middle(self):
        said = {10: 1, 30: 2, 50: 3, 70: 1, 90: 2}
        leave, enter = switch(rows(100, said), rows(100, said), BLANK, band=15)

        self.assertEqual(leave, enter)
        # The switch is near two thirds of the overlap, and not in a piece.
        self.assertTrue(60 <= leave <= 72)
        self.assertEqual(written(rows(100, said), rows(100, said)), [1, 2, 3, 1, 2])

    def test_a_piece_that_the_later_table_writes_later_is_written_once(self):
        # Around the aim of the switch, the later table writes every piece
        # four frames after the earlier table does. A switch at one frame
        # between the two places of a piece would write it twice or not at
        # all.
        earlier = rows(100, {10: 1, 30: 2, 50: 3, 62: 1, 66: 2, 70: 3, 90: 1})
        later = rows(100, {14: 1, 34: 2, 54: 3, 66: 1, 70: 2, 74: 3, 94: 1})

        self.assertEqual(written(earlier, later), [1, 2, 3, 1, 2, 3, 1])

    def test_a_piece_that_both_tables_hold_is_not_cut_in_two(self):
        held = {frame: 2 for frame in range(55, 80)}
        earlier, later = rows(100, {10: 1, **held, 90: 3}), rows(100, {10: 1, **held, 90: 3})
        leave, enter = switch(earlier, later, BLANK, band=15)

        self.assertFalse(55 < leave < 80 and leave == enter)

    def test_tables_that_have_nothing_in_common_switch_in_the_middle(self):
        earlier = rows(100, {frame: 1 for frame in range(100)})
        later = rows(100, {frame: 2 for frame in range(100)})

        self.assertEqual(switch(earlier, later, BLANK, band=15), (50, 50))


if __name__ == "__main__":
    unittest.main()
