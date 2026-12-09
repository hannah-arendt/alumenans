"""The lexicon: is this a word? Asked of a made-up language; what a
pack's dictionary knows is tested with the pack."""

import unittest

from alumenans import languages
from alumenans.lexicon import Lexicon, vocabulary_words

# No dictionary: a word is a form of itself only.
XX = languages.Language("xx", same_letters={"ä": "a"}, fillers=frozenset({"um", "mhm"}))


class LexiconTests(unittest.TestCase):
    def test_a_filler_is_known_however_long_it_is_drawn_out(self):
        lexicon = Lexicon(XX)
        for word in ("Um,", "u-u-um", "Mm-hm."):
            self.assertTrue(lexicon.knows(word), word)
        # Folding is for fillers only: it makes no other word known.
        self.assertFalse(Lexicon(XX, ["sum"]).knows("summ"))

    def test_text_without_a_letter_is_not_asked_about(self):
        lexicon = Lexicon(XX)
        for word in ("—", "2020", "...", ""):
            self.assertTrue(lexicon.knows(word), word)

    def test_vocabularies_add_up_and_their_words_are_compared_as_the_language_compares(self):
        lexicon = Lexicon(XX, ["Märta\n", "crowdfunding"])
        for word in ("marta", "MÄRTA", "«Crowdfunding»,"):
            self.assertTrue(lexicon.knows(word), word)
        for word in ("house", "Martas"):
            self.assertFalse(lexicon.knows(word), word)

    def test_a_vocabulary_is_a_plain_list_with_spellings_after_a_comma(self):
        text = "=== PEOPLE ===\n--- musicians ---\nBoris Akunin, Chkhartishvili\n\nGreenpeace\n"
        self.assertEqual(
            list(vocabulary_words(text, XX)), ["boris", "akunin", "chkhartishvili", "greenpeace"]
        )


if __name__ == "__main__":
    unittest.main()
