"""GLiNER, run on ONNX Runtime: a model that is given a text and prompts,
and scores every run of up to `WIDEST` words of the text against every
prompt.

What is here is the model's own arithmetic, the same as in the `gliner`
package that trained it: how a text is cut into words, how the prompts and
the words are laid out for the network, and which of its scores are
answers. It knows nothing of categories or detectors.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import NamedTuple, Sequence

import numpy as np

# A word as the model was trained to see one. Not the program's own word
# pattern: a punctuation mark is a word here.
WORD = re.compile(r"\w+(?:[-_]\w+)*|\S")
# The longest run of words the model scores, and the most words it reads
# in one go: what is past them is not read.
WIDEST = 12
MOST_WORDS = 384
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


class Gliner:
    def __init__(self, tokenizer, session) -> None:
        self._tokenizer = tokenizer
        self._session = session

    def read(self, text: str, prompts: Sequence[str], threshold: float) -> list[Answer]:
        """What in the text answers a prompt, in characters of the text."""

        words = list(WORD.finditer(text))[:MOST_WORDS]
        if not words:
            return []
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
