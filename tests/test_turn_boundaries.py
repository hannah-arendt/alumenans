#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Turn boundaries.

This grew out of comparing two proofreads of the same interview: a full
one done by a person, and one where they fixed only what the program
showed. The difference was 111 places, and a third of them turned out to
be not spelling but torn and glued-together turns.
"""

import unittest


from alumenans.transcription.core import (
    TranscriptTurn,
    merge_transcript_turns,
    unfinished_phrase,
)


def turn(start, end, speaker, text):
    return TranscriptTurn(start=start, end=end, speaker=speaker, text=text)


class UnfinishedPhraseTests(unittest.TestCase):
    def test_a_preposition_cannot_end_a_phrase(self):
        for tail in ("цепляют вот в", "узнала про это и", "думаю о том, что"):
            with self.subTest(tail=tail):
                self.assertTrue(unfinished_phrase(tail))

    def test_a_hanging_comma_is_the_same_thing(self):
        self.assertTrue(unfinished_phrase("это же сервис Яндекса,"))

    def test_a_finished_phrase_is_left_alone(self):
        for finished in ("Я отписалась.", "Хорошо!", "А почему?", "Ну вот…"):
            with self.subTest(finished=finished):
                self.assertFalse(unfinished_phrase(finished))

    def test_nothing_is_not_unfinished(self):
        self.assertFalse(unfinished_phrase(""))
        self.assertFalse(unfinished_phrase("   "))


class MergingTests(unittest.TestCase):
    """A pause in the middle of a thought is not the end of a turn."""

    def test_a_long_pause_inside_a_phrase_does_not_split_the_turn(self):
        # Three seconds of silence after «о том, что» ("about the fact that")
        # — the person is thinking.
        turns = [
            turn(0.0, 10.0, 1, "Я всё время думаю о том, что"),
            turn(13.4, 20.0, 1, "Травмы нашего общества никуда не делись."),
        ]
        merged = merge_transcript_turns(turns)
        self.assertEqual(len(merged), 1)
        self.assertIn("думаю о том, что Травмы", merged[0].text)

    def test_a_long_pause_after_a_finished_phrase_still_splits(self):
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
