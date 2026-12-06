"""The lexicon: is this a word?"""

import unittest

from alumenans.lexicon import Lexicon, study_lexicon, vocabulary_words


class LexiconTests(unittest.TestCase):
    def test_a_word_of_the_dictionary_is_known_in_any_form(self):
        lexicon = Lexicon()
        for word in ("дом", "домами", "Привет,", "«Ёлка»", "как-то"):
            self.assertTrue(lexicon.knows(word), word)
        self.assertFalse(lexicon.knows("мжно"))

    def test_a_filler_is_known_however_long_it_is_drawn_out(self):
        lexicon = Lexicon()
        for word in ("э", "ээ", "э-э-э", "Э-э-э...", "мгм", "м-м-м", "угу", "аэ"):
            self.assertTrue(lexicon.knows(word), word)
        # Folding is for fillers only: it makes no other word known.
        self.assertFalse(lexicon.knows("мжжно"))

    def test_text_without_a_letter_is_not_asked_about(self):
        lexicon = Lexicon()
        for word in ("—", "2020", "...", ""):
            self.assertTrue(lexicon.knows(word), word)

    def test_a_vocabulary_makes_a_word_known_in_its_forms(self):
        self.assertFalse(Lexicon().knows("задонатила"))
        lexicon = Lexicon(["задонатить\nМарем\n"])
        for word in ("задонатить", "задонатила", "Задонатили,", "Марем"):
            self.assertTrue(lexicon.knows(word), word)
        self.assertFalse(lexicon.knows("мжно"))

    def test_a_name_is_known_in_the_cases_it_is_said_in(self):
        lexicon = Lexicon(["Пакман\nБаунов\nМедиазона\nРосстат"])
        for word in (
            "Пакмана", "Пакману", "Пакманом",
            "Баунова", "Бауновым",
            "Медиазоны", "Медиазоне", "Медиазону",
            "Росстата", "Росстату",
        ):
            self.assertTrue(lexicon.knows(word), word)

    def test_vocabularies_add_up(self):
        lexicon = Lexicon(["задонатить", "краудфандинг"])
        self.assertTrue(lexicon.knows("задонатил"))
        self.assertTrue(lexicon.knows("краудфандинга"))

    def test_a_vocabulary_is_a_plain_list_with_spellings_after_a_comma(self):
        text = "=== ПЕРСОНЫ ===\n--- музыканты ---\nБорис Акунин, Чхартишвили\n\nGreenpeace\n"
        self.assertEqual(
            list(vocabulary_words(text)), ["борис", "акунин", "чхартишвили", "greenpeace"]
        )

    def test_the_lexicon_of_a_study_has_the_shipped_names(self):
        self.assertFalse(Lexicon().knows("Вахштайн"))
        lexicon = study_lexicon(["задонатить"])
        self.assertTrue(lexicon.knows("Вахштайн"))
        self.assertTrue(lexicon.knows("задонатили"))


if __name__ == "__main__":
    unittest.main()
