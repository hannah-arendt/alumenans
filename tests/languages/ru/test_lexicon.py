"""What the Russian pack takes for a word: its dictionary, its fillers
and the names it ships."""

import unittest

from alumenans import languages
from alumenans.lexicon import Lexicon, Vocabulary, in_dictionary, study_lexicon

RU = languages.get("ru")


class LexiconTests(unittest.TestCase):
    def test_a_word_of_the_dictionary_is_known_in_any_form(self):
        lexicon = Lexicon(RU)
        for word in ("дом", "домами", "Привет,", "«Ёлка»", "как-то"):
            self.assertTrue(lexicon.knows(word), word)
        self.assertFalse(lexicon.knows("мжно"))

    def test_the_dictionary_gives_the_base_form(self):
        self.assertIn("петров", RU.dictionary.base_forms("петровым"))

    def test_a_filler_is_known_however_long_it_is_drawn_out(self):
        lexicon = Lexicon(RU)
        for word in ("э", "ээ", "э-э-э", "Э-э-э...", "мгм", "м-м-м", "угу", "аэ"):
            self.assertTrue(lexicon.knows(word), word)
        # Folding is for fillers only: it makes no other word known.
        self.assertFalse(lexicon.knows("мжжно"))

    def test_a_vocabulary_makes_a_word_known_in_its_forms(self):
        self.assertFalse(Lexicon(RU).knows("задонатила"))
        lexicon = Lexicon(RU, [Vocabulary.of(["задонатить", "Марем"])])
        for word in ("задонатить", "задонатила", "Задонатили,", "Марем"):
            self.assertTrue(lexicon.knows(word), word)
        self.assertFalse(lexicon.knows("мжно"))

    def test_a_name_is_known_in_the_cases_it_is_said_in(self):
        lexicon = Lexicon(RU, [Vocabulary.of(["Пакман", "Баунов", "Медиазона", "Росстат"])])
        for word in (
            "Пакмана", "Пакману", "Пакманом",
            "Баунова", "Бауновым",
            "Медиазоны", "Медиазоне", "Медиазону",
            "Росстата", "Росстату",
        ):
            self.assertTrue(lexicon.knows(word), word)

    def test_the_lexicon_of_a_study_has_the_shipped_names(self):
        self.assertFalse(Lexicon(RU).knows("Вахштайн"))
        lexicon = study_lexicon(RU, Vocabulary.of(["задонатить"]))
        self.assertTrue(lexicon.knows("Вахштайн"))
        self.assertTrue(lexicon.knows("задонатили"))



class DictionaryTests(unittest.TestCase):
    """Telling a name from an ordinary word."""

    def known(self, word):
        return in_dictionary(word, RU)

    def test_ordinary_words_are_recognised(self):
        for word in ("морем", "хоспис", "работа"):
            with self.subTest(word=word):
                self.assertTrue(self.known(word))

    def test_invented_forms_are_not(self):
        for word in ("Марем", "Морел", "Федермессер", "Нюфедраместер"):
            with self.subTest(word=word):
                self.assertFalse(self.known(word))

    def test_case_and_yo_do_not_matter(self):
        self.assertEqual(self.known("Морем"), self.known("морем"))
        self.assertTrue(self.known("ёлка"))

    def test_junk_is_not_a_word(self):
        for word in ("", " ", "—", "1"):
            with self.subTest(word=word):
                self.assertFalse(self.known(word))


if __name__ == "__main__":
    unittest.main()
