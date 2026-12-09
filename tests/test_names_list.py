"""A list of names as a detector.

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


if __name__ == "__main__":
    unittest.main()
