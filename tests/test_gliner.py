"""GLiNER's arithmetic around the network: what the network is given and
which of its scores are answers. The network itself is a stand-in."""

import unittest
from types import SimpleNamespace

import numpy as np

from alumenans.anonymization import gliner
from alumenans.anonymization.gliner import Answer, Gliner


def table(words, prompts, **scores):
    """A table of scores: `first_last_prompt=score`, the rest near zero."""

    made = np.full((words, gliner.WIDEST, prompts), 0.01)
    for place, score in scores.items():
        first, last, prompt = (int(number) for number in place.strip("_").split("_"))
        made[first, last - first, prompt] = score
    return made


class Tokenizer:
    """Cuts every word in pieces of three letters, between two marks."""

    def encode(self, words, is_pretokenized):
        pieces = [(place, word[at : at + 3]) for place, word in enumerate(words) for at in range(0, len(word), 3)]
        return SimpleNamespace(
            ids=[1, *(len(piece) for _, piece in pieces), 2],
            word_ids=[None, *(place for place, _ in pieces), None],
        )


class Network:
    """Answers each call with the next of its tables of scores, and keeps
    what each call gave it."""

    def __init__(self, *scores):
        self.scores = scores
        self.given = []

    def run(self, names, given):
        self.given.append(given)
        scores = self.scores[len(self.given) - 1]
        return [np.log(scores / (1 - scores))[None]]


class ChosenTests(unittest.TestCase):
    def test_what_scores_above_the_threshold_is_an_answer_in_the_order_of_the_text(self):
        scores = table(5, 2, _3_4_1=0.9, _0_0_0=0.6, _2_2_0=0.3)
        self.assertEqual(gliner.chosen(scores, 0.4), [(0, 0, 0, 0.6), (3, 4, 1, 0.9)])

    def test_of_two_that_share_a_word_the_surer_is_kept(self):
        scores = table(5, 2, _0_1_0=0.7, _1_2_1=0.8, _1_1_0=0.5, _3_3_0=0.5)
        self.assertEqual(gliner.chosen(scores, 0.4), [(1, 2, 1, 0.8), (3, 3, 0, 0.5)])

    def test_a_run_that_ends_past_the_text_is_no_answer(self):
        scores = table(3, 1, _2_3_0=0.9)
        self.assertEqual(gliner.chosen(scores, 0.4), [])


class PiecesTests(unittest.TestCase):
    def pieces(self, text, most):
        words = list(gliner.WORD.finditer(text))
        return [" ".join(word.group() for word in piece) for piece in gliner.pieces(words, most)]

    def test_a_text_that_fits_is_one_piece(self):
        self.assertEqual(self.pieces("One two. Three!", 5), ["One two . Three !"])

    def test_a_longer_text_is_cut_after_the_last_sentence_that_fits(self):
        self.assertEqual(
            self.pieces("One two. Three? Five six seven. Eight", 7),
            ["One two . Three ?", "Five six seven . Eight"],
        )

    def test_a_piece_without_the_end_of_a_sentence_is_cut_where_it_is_full(self):
        self.assertEqual(self.pieces("one two three four five", 2), ["one two", "three four", "five"])

    def test_no_words_are_no_pieces(self):
        self.assertEqual(self.pieces("  \n", 5), [])


class ReadTests(unittest.TestCase):
    def test_an_answer_is_given_in_characters_of_the_text(self):
        network = Network(table(5, 2, _0_1_1=0.9, _4_4_0=0.7))
        answers = Gliner(Tokenizer(), network).read("Ann Lee, of  Oslo", ["place", "person"], 0.4)
        self.assertEqual([tuple(answer[:3]) for answer in answers], [(0, 7, "person"), (13, 17, "place")])
        self.assertIsInstance(answers[0], Answer)
        self.assertAlmostEqual(answers[0].score, 0.9)

    def test_the_network_is_given_the_prompts_then_the_words_numbered_at_their_first_piece(self):
        network = Network(table(3, 1))
        Gliner(Tokenizer(), network).read("Anna-Maria, here", ["person"], 0.4)
        given = network.given[0]
        # "<<ENT>>" is three pieces, "person" two, "<<SEP>>" three; then
        # "Anna-Maria" in four, "," and "here" in two.
        self.assertEqual(given["words_mask"].tolist(), [[0] * 9 + [1, 0, 0, 0, 2, 3, 0] + [0]])
        self.assertEqual(given["input_ids"].shape, given["attention_mask"].shape)
        self.assertEqual(given["text_lengths"].tolist(), [[3]])
        self.assertEqual(given["span_idx"].shape, (1, 3 * gliner.WIDEST, 2))
        self.assertEqual(given["span_idx"][0, : gliner.WIDEST + 1].tolist()[:4], [[0, 0], [0, 1], [0, 2], [0, 0]])
        self.assertEqual(int(given["span_mask"].sum()), 3 + 2 + 1)

    def test_a_text_without_words_is_not_shown_to_the_network(self):
        self.assertEqual(Gliner(Tokenizer(), None).read("  \n", ["person"], 0.4), [])

    def test_a_text_of_more_words_than_the_model_reads_in_one_go_is_read_piece_by_piece(self):
        text = "a " * (gliner.MOST_WORDS - 1) + ". Ann Lee"
        network = Network(table(gliner.MOST_WORDS, 1), table(2, 1, _0_1_0=0.9))
        answers = Gliner(Tokenizer(), network).read(text, ["person"], 0.4)
        self.assertEqual([given["text_lengths"].tolist() for given in network.given], [[[gliner.MOST_WORDS]], [[2]]])
        self.assertEqual([text[answer.start : answer.stop] for answer in answers], ["Ann Lee"])


if __name__ == "__main__":
    unittest.main()
