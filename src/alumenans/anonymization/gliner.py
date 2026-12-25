"""GLiNER, run on ONNX Runtime: a model that is given a text and prompts,
and scores every run of up to `WIDEST` words of the text against every prompt.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterator, NamedTuple, Sequence

import numpy as np

# A word as the model was trained to see one. Not the program's own word
# pattern: a punctuation mark is a word here.
WORD = re.compile(r"\w+(?:[-_]\w+)*|\S")
# The longest run of words the model scores: `max_width` in the model's
# configuration.
WIDEST = 12
# The most words the model is given in one go. The model's own limit is 384
# words (`max_len` in its configuration), but in pieces that are fuller
# than this it names the kind of a place worse: a city becomes an address
# or a country (measured with `tools/corpus.py detectors`).
MOST_WORDS = 256
# Punctuation marks that end a sentence.
# This list is enough for the languages we currently have packs for;
# TODO: once we add a language that uses other marks, let each language pack supply its own list.
STOPS = frozenset(".!?\N{HORIZONTAL ELLIPSIS}")
# What a prompt begins with, and what ends the prompts.
PROMPT, END = "<<ENT>>", "<<SEP>>"


class Answer(NamedTuple):
    start: int
    stop: int
    prompt: str
    score: float


def chosen(scores: np.ndarray, threshold: float) -> list[tuple[int, int, int, float]]:
    """The answers in a table of scores, by word, width and prompt: the
    runs of words that score above the threshold, and of two that share a
    word the surer one. Each is its first and last word, its prompt and
    its score, in the order of the text."""

    count = len(scores)
    above = sorted(
        (
            (float(scores[first, width, prompt]), int(first), int(first + width), int(prompt))
            for first, width, prompt in zip(*np.nonzero(scores > threshold))
            if first + width < count
        ),
        key=lambda answer: -answer[0],
    )
    kept: list[tuple[int, int, int, float]] = []
    for score, first, last, prompt in above:
        if all(first > other_last or other_first > last for other_first, other_last, _, _ in kept):
            kept.append((first, last, prompt, score))
    return sorted(kept)


def pieces(words: list[re.Match], most: int = MOST_WORDS) -> Iterator[list[re.Match]]:
    """The words in the pieces that the model reads one at a time, each of
    at most `most` words. A piece ends after the last mark that ends a
    sentence, so that the model reads whole sentences. A piece that has no
    such mark ends where it is full."""

    while len(words) > most:
        cut = next((place + 1 for place in reversed(range(most)) if words[place].group() in STOPS), most)
        yield words[:cut]
        words = words[cut:]
    if words:
        yield words


class Gliner:
    def __init__(self, tokenizer, session) -> None:
        self._tokenizer = tokenizer
        self._session = session

    def read(self, text: str, prompts: Sequence[str], threshold: float) -> list[Answer]:
        """What in the text answers a prompt, in characters of the text.
        A text of more than `MOST_WORDS` words is read piece by piece
        (`pieces`), and no answer reaches from one piece into the next."""

        return [
            answer
            for words in pieces(list(WORD.finditer(text)))
            for answer in self._read(words, prompts, threshold)
        ]

    def _read(self, words: list[re.Match], prompts: Sequence[str], threshold: float) -> list[Answer]:
        """The answers in words that the model reads in one go."""

        asked = [piece for prompt in prompts for piece in (PROMPT, prompt)] + [END]
        encoding = self._tokenizer.encode(asked + [word.group() for word in words], is_pretokenized=True)
        # The network reads pieces of words. The first piece of each word
        # of the text carries the word's number, from 1; all else is 0.
        numbers, before = [], None
        for word in encoding.word_ids:
            first = word is not None and word != before and word >= len(asked)
            numbers.append(word - len(asked) + 1 if first else 0)
            before = word
        # Every run of words, by its first and its last; those that end
        # past the text are masked.
        firsts = np.repeat(np.arange(len(words)), WIDEST)
        lasts = firsts + np.tile(np.arange(WIDEST), len(words))
        inside = lasts < len(words)
        logits = self._session.run(
            ["logits"],
            {
                "input_ids": np.array([encoding.ids], dtype=np.int64),
                "attention_mask": np.ones((1, len(encoding.ids)), dtype=np.int64),
                "words_mask": np.array([numbers], dtype=np.int64),
                "text_lengths": np.array([[len(words)]], dtype=np.int64),
                "span_idx": (np.stack([firsts, lasts], axis=1) * inside[:, None])[None].astype(np.int64),
                "span_mask": inside[None],
            },
        )[0][0]
        scores = 1 / (1 + np.exp(-logits.astype(np.float64)))
        return [
            Answer(words[first].start(), words[last].end(), prompts[prompt], score)
            for first, last, prompt, score in chosen(scores, threshold)
        ]


def load(folder: Path) -> Gliner:
    """The model from its files. Nothing here reaches the network."""

    import onnxruntime
    from tokenizers import Tokenizer

    return Gliner(
        Tokenizer.from_file(str(folder / "tokenizer.json")),
        onnxruntime.InferenceSession(str(folder / "onnx" / "model.onnx"), providers=["CPUExecutionProvider"]),
    )
