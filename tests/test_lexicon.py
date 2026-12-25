"""The lexicon: is this a word? Asked of a made-up language; what a
pack's dictionary knows is tested with the pack."""

import tempfile
import unittest
from pathlib import Path

from alumenans import languages
from alumenans.lexicon import Entry, Lexicon, Vocabulary, read_vocabulary

# No dictionary: a word is a form of itself only.
XX = languages.Language("xx", same_letters={"ä": "a"}, fillers=frozenset({"um", "mhm"}))


class LexiconTests(unittest.TestCase):
    def test_a_filler_is_known_however_long_it_is_drawn_out(self):
        lexicon = Lexicon(XX)
        for word in ("Um,", "u-u-um", "Mm-hm."):
            self.assertTrue(lexicon.knows(word), word)
        # Folding is for fillers only: it makes no other word known.
        self.assertFalse(Lexicon(XX, [Vocabulary.of(["sum"])]).knows("summ"))

    def test_text_without_a_letter_is_not_asked_about(self):
        lexicon = Lexicon(XX)
        for word in ("—", "2020", "...", ""):
            self.assertTrue(lexicon.knows(word), word)

    def test_vocabularies_add_up_and_their_words_are_compared_as_the_language_compares(self):
        lexicon = Lexicon(XX, [Vocabulary.of(["Märta"]), Vocabulary.of(["crowdfunding"])])
        for word in ("marta", "MÄRTA", "«Crowdfunding»,"):
            self.assertTrue(lexicon.knows(word), word)
        for word in ("house", "Martas"):
            self.assertFalse(lexicon.knows(word), word)

    def test_every_word_of_every_spelling_of_an_entry_is_known(self):
        lexicon = Lexicon(XX, [Vocabulary((Entry(("Boris Akunin", "Chkhartishvili"), "person"),))])
        for word in ("Boris", "Akunin", "Chkhartishvili"):
            self.assertTrue(lexicon.knows(word), word)


class VocabularyFileTests(unittest.TestCase):
    def read(self, content):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "names.txt")
            path.write_text(content, encoding="utf-8")
            return read_vocabulary(path)

    def test_a_line_is_an_entry_with_other_spellings_after_a_comma(self):
        self.assertEqual(
            self.read("crowdfunding\n\nto donate, donating\n"),
            Vocabulary((Entry(("crowdfunding",)), Entry(("to donate", "donating")))),
        )

    def test_a_heading_is_the_category_of_the_entries_under_it(self):
        self.assertEqual(
            self.read("crowdfunding\n=== person ===\nBoris Akunin, Chkhartishvili\n\n===org===\nGreenpeace\n"),
            Vocabulary((
                Entry(("crowdfunding",)),
                Entry(("Boris Akunin", "Chkhartishvili"), "person"),
                Entry(("Greenpeace",), "org"),
            )),
        )

    def test_a_heading_that_is_no_category_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "names.txt: 'persn'"):
            self.read("=== persn ===\nBoris Akunin\n")


if __name__ == "__main__":
    unittest.main()
