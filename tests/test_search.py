"""Finding words in a transcript, in a made-up language."""

import unittest

from alumenans import languages
from alumenans.document.transcript import from_machine_turns, span_words
from alumenans.search import find_words

XX = languages.Language("xx", same_letters={"ä": "a"})


def found(query, *turns):
    """The words of each place found, in a transcript of these turns."""

    transcript = from_machine_turns([{"speaker": 1, "words": [{"text": text}]} for text in turns])
    return [
        " ".join(word.text for word in span_words(transcript, span))
        for span in find_words(transcript, query, XX)
    ]


class FindWordsTests(unittest.TestCase):
    def test_case_same_letters_and_punctuation_do_not_count(self):
        self.assertEqual(found("märta", "Marta, hello.", "«MÄRTA»"), ["Marta,", "«MÄRTA»"])

    def test_a_part_of_a_word_finds_the_whole_word_once(self):
        self.assertEqual(found("an", "Banana and tea"), ["Banana", "and"])

    def test_several_words_are_found_in_a_row_inside_one_turn(self):
        self.assertEqual(found("anna sa", "Anna, said Anna", "said Anna so said"), ["Anna, said"])

    def test_places_do_not_overlap(self):
        self.assertEqual(found("no no", "No no no no no"), ["No no", "no no"])

    def test_a_query_without_a_letter_or_a_digit_finds_nothing(self):
        for query in ("", " ", "—"):
            self.assertEqual(found(query, "Anna — said"), [], query)


if __name__ == "__main__":
    unittest.main()
