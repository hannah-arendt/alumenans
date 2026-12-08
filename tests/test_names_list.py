"""A list of names as a detector, and the Russian list of public names.

A list is written in base forms, and in speech a name is almost never in
its base form: while the comparison was literal, a name that was in the
list from the very start still stayed in the transcript.
"""

import tempfile
import unittest
from pathlib import Path

from alumenans import languages, lexicon
from alumenans.detection.detectors import names_list

RU = languages.get("ru")
PUBLIC_NAMES = next(detector for detector in RU.detectors if detector.name == "public_names")


def found(detector, text):
    return [(text[item.start : item.stop], item.category) for item in detector.read(text)]


class ListFileTests(unittest.TestCase):
    def listed(self, content, text):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "names.txt")
            path.write_text(content, encoding="utf-8")
            return found(names_list(path, lambda word: lexicon.base_forms(word, RU)), text)

    def test_a_heading_is_the_category_of_the_names_under_it(self):
        self.assertEqual(
            self.listed("=== person ===\nЗемфира\n\n===org===\nGreenpeace\n", "Земфира и Greenpeace."),
            [("Земфира", "person"), ("Greenpeace", "org")],
        )

    def test_a_name_before_the_first_heading_is_an_error(self):
        # Not dropped silently, and not guessed at.
        with self.assertRaisesRegex(ValueError, "names.txt"):
            self.listed("Земфира\n\n=== org ===\nGreenpeace\n", "Земфира и Greenpeace.")

    def test_comments_are_skipped_and_other_spellings_are_names_too(self):
        content = "=== person ===\n--- Musicians ---\nЗемфира, Рамазанова\n"
        self.assertEqual(
            self.listed(content, "Музыканты: Земфира, она же Рамазанова."),
            [("Земфира", "person"), ("Рамазанова", "person")],
        )


class RussianPublicNamesTests(unittest.TestCase):
    def find(self, text):
        return found(PUBLIC_NAMES, text)

    def test_the_shipped_list_has_both_categories(self):
        # If reading the sections breaks, one of the two goes missing.
        self.assertEqual(
            {category for _, category in self.find("Читаю Екатерину Шульман и Медиазону.")},
            {"person", "org"},
        )

    def test_a_name_is_found_in_any_case_form(self):
        for phrase, form in (
            ("Я слушаю Земфиру каждый день.", "Земфиру"),
            ("Мы говорили о Земфире.", "Земфире"),
            ("Земфира выступала тогда.", "Земфира"),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(self.find(phrase), [(form, "person")])

    def test_a_two_word_name_is_found_whole_and_the_longest_name_wins(self):
        # The surname alone is in the list too.
        self.assertEqual(self.find("Читаю Екатерину Шульман."), [("Екатерину Шульман", "person")])
        self.assertEqual(self.find("Читаю Шульман."), [("Шульман", "person")])

    def test_a_name_in_lower_case_is_not_a_name(self):
        # "Help needed" is a real foundation, and the same words very often
        # mean what they say.
        self.assertEqual(self.find("Здесь нужна помощь, срочно."), [])
        self.assertEqual(self.find("мне нужна вера в людей"), [])

    def test_a_capital_letter_or_quotation_marks_make_it_a_name(self):
        self.assertEqual(self.find("Перевела в Нужна помощь."), [("Нужна помощь", "org")])
        self.assertEqual(self.find("Фонд «нужна помощь» собрал."), [("нужна помощь", "org")])


if __name__ == "__main__":
    unittest.main()
