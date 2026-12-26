"""Tests of `alumenans.transcription.turns`."""

import unittest

from alumenans.transcription.decoding import TimedWord
from alumenans.transcription.diarization import DiarizedSpan
from alumenans.transcription.turns import turns_of


def said(turns):
    return [(turn.speaker, turn.text) for turn in turns]


class TurnsTests(unittest.TestCase):
    def test_a_word_gets_the_speaker_of_its_span(self):
        turns = turns_of(
            [TimedWord(1, 2, "Первый"), TimedWord(2.1, 3, "вопрос."), TimedWord(10, 11, "Ответ.")],
            [DiarizedSpan(0, 5, 1), DiarizedSpan(5, 15, 2)],
        )

        self.assertEqual(said(turns), [(1, "Первый вопрос."), (2, "Ответ.")])
        self.assertEqual((turns[0].start, turns[0].end), (1, 3))

    def test_a_turn_ends_where_the_speaker_changes_even_inside_a_sentence(self):
        turns = turns_of(
            [
                TimedWord(0.2, 1.0, "Предыдущий"),
                TimedWord(1.0, 1.2, "ответ."),
                TimedWord(1.2, 2.0, "Извини,"),
                TimedWord(2.1, 3.0, "повтори"),
                TimedWord(3.1, 4.5, "пожалуйста."),
                TimedWord(6.1, 6.6, "Угу."),
            ],
            [DiarizedSpan(0, 3.5, 1), DiarizedSpan(3.5, 5.5, 2), DiarizedSpan(6, 7, 1)],
        )

        self.assertEqual(
            said(turns),
            [(1, "Предыдущий ответ. Извини, повтори"), (2, "пожалуйста."), (1, "Угу.")],
        )

    def test_a_speaker_who_pauses_goes_on_in_the_same_turn(self):
        turns = turns_of(
            [TimedWord(1, 2, "Отписалась."), TimedWord(3.2, 4, "Совсем."), TimedWord(47.4, 49, "Потом")],
            [DiarizedSpan(0, 50, 1)],
        )

        self.assertEqual(said(turns), [(1, "Отписалась. Совсем. Потом")])

    def test_a_word_outside_every_span_gets_the_nearest_speaker(self):
        turns = turns_of(
            [TimedWord(0.2, 0.6, "Да."), TimedWord(40, 41, "Нет.")],
            [DiarizedSpan(1, 5, 1), DiarizedSpan(5, 15, 2)],
        )

        self.assertEqual(said(turns), [(1, "Да."), (2, "Нет.")])

    def test_a_dash_that_opens_an_utterance_is_dropped_and_another_dash_is_kept(self):
        turns = turns_of(
            [
                TimedWord(1, 2, "Вопрос?"),
                TimedWord(2.1, 2.2, "—"),
                TimedWord(2.2, 3, "Ответ"),
                TimedWord(3.1, 3.2, "—"),
                TimedWord(3.2, 4, "это"),
                TimedWord(4.1, 5, "да."),
                TimedWord(5.2, 5.3, "—"),
                TimedWord(5.3, 6, "Угу."),
                TimedWord(20, 21, "—Ясно."),
            ],
            [DiarizedSpan(0, 2.05, 1), DiarizedSpan(2.05, 15, 2), DiarizedSpan(15, 25, 1)],
        )

        self.assertEqual(said(turns), [(1, "Вопрос?"), (2, "Ответ — это да. Угу."), (1, "Ясно.")])
        self.assertEqual(turns[1].start, 2.2)


if __name__ == "__main__":
    unittest.main()
