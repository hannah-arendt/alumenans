#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Turn boundaries: neighbouring turns of one voice are joined at a short pause."""

import unittest


from alumenans.transcription.core import (
    TranscriptTurn,
    merge_transcript_turns,
)


def turn(start, end, speaker, text):
    return TranscriptTurn(start=start, end=end, speaker=speaker, text=text)


class MergingTests(unittest.TestCase):
    def test_a_long_pause_splits(self):
        turns = [
            turn(0.0, 10.0, 1, "Я отписалась."),
            turn(13.4, 20.0, 1, "А потом снова подписалась."),
        ]
        self.assertEqual(len(merge_transcript_turns(turns)), 2)

    def test_a_different_speaker_is_never_merged(self):
        # Even mid-word: another speaker's speech stays theirs.
        turns = [
            turn(0.0, 10.0, 1, "Я думаю о том, что"),
            turn(11.0, 20.0, 2, "Угу."),
        ]
        self.assertEqual(len(merge_transcript_turns(turns)), 2)

    def test_a_short_pause_merges_as_before(self):
        turns = [
            turn(0.0, 10.0, 1, "Я отписалась."),
            turn(10.5, 20.0, 1, "Совсем."),
        ]
        self.assertEqual(len(merge_transcript_turns(turns)), 1)


if __name__ == "__main__":
    unittest.main()
