"""A pseudonym in the form of the Russian words it replaces."""

import unittest

from alumenans import languages

RU = languages.get("ru")


class FormsTests(unittest.TestCase):
    def formed(self, pseudonym, text, fragment):
        start = text.index(fragment)
        return RU.in_form_of(pseudonym, text, start, start + len(fragment))

    def test_a_pseudonym_takes_the_case_of_the_words_it_replaces(self):
        for text, fragment, pseudonym, expected in (
            ("Вчера я звонила Ирине Михайловой, а «Ромашка» молчит.", "Ирине Михайловой", "Персона 1", "Персоне 1"),
            ("Вчера я звонила Ирине Михайловой, а «Ромашка» молчит.", "Ромашка", "Организация 2", "Организация 2"),
            ("Ирина Михайлова работает с Ромашкой, ей 40 лет.", "Ромашкой", "Организация 2", "Организацией 2"),
            ("Про Ирину говорили в Казани.", "Ирину", "Персона 1", "Персону 1"),
            ("Про Ирину говорили в Казани.", "Казани", "Город 1", "Городе 1"),
        ):
            with self.subTest(text=text, fragment=fragment):
                self.assertEqual(self.formed(pseudonym, text, fragment), expected)


if __name__ == "__main__":
    unittest.main()
