"""A list of names as a detector.

A list is written in base forms, and in speech a name is almost never in
its base form: while the comparison was literal, a name that was in the
list from the very start still stayed in the transcript.
"""

import unittest

from alumenans import languages, lexicon
from alumenans.anonymization.detectors import names_list
from alumenans.lexicon import Entry, Vocabulary

RU = languages.get("ru")


def found(detector, text):
    return [(text[item.start : item.stop], item.category) for item in detector.read(text)]


class NamesListTests(unittest.TestCase):
    def listed(self, entries, text):
        detector = names_list(Vocabulary(tuple(entries)), lambda word: lexicon.base_forms(word, RU))
        return found(detector, text)

    def test_a_name_is_found_under_the_category_of_its_entry(self):
        self.assertEqual(
            self.listed(
                [Entry(("Земфира",), "person"), Entry(("Greenpeace",), "org")], "Земфира и Greenpeace."
            ),
            [("Земфира", "person"), ("Greenpeace", "org")],
        )

    def test_an_entry_without_a_category_is_not_found(self):
        self.assertEqual(
            self.listed([Entry(("Земфира",)), Entry(("Greenpeace",), "org")], "Земфира и Greenpeace."),
            [("Greenpeace", "org")],
        )

    def test_other_spellings_are_names_too(self):
        self.assertEqual(
            self.listed(
                [Entry(("Земфира", "Рамазанова"), "person")], "Музыканты: Земфира, она же Рамазанова."
            ),
            [("Земфира", "person"), ("Рамазанова", "person")],
        )


if __name__ == "__main__":
    unittest.main()
