"""Detectors: what reads a text and says which of it looks like personal
data.

A language lists its own detectors (`Language.detectors`); nothing here
decides which a language has. This module holds the type and the pieces
that are not about any language, for a pack to use or not: the contact
patterns, a detector of the names in a vocabulary, one that asks GLiNER,
and detectors that only speak against.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Callable, Iterable, Mapping, NamedTuple

from alumenans.anonymization import CATEGORIES
from alumenans.errors import UserError
from alumenans.lexicon import Reading, Vocabulary, agree
from alumenans.models import Model
from alumenans.text import WORD, bare


class Found(NamedTuple):
    """What a detector says of a piece of a text. A detector knows nothing
    of words and turns, so the piece is given in characters."""

    start: int
    stop: int
    # One of `anonymization.ALL_CATEGORIES`.
    category: str
    # From 0 to 1: how sure the detector is; 1 for one that cannot say.
    # Below 0, it speaks against: this is not of that category.
    score: float = 1.0


class DetectorsError(UserError):
    """The detectors of a language could not be loaded. The message is
    written for the user."""


@dataclass(frozen=True)
class Detector:
    # What a claim says it came from.
    name: str
    read: Callable[[str], list[Found]]
    # The models it needs. It can run when their files are there.
    models: tuple[Model, ...] = ()
    # Loads what the detector needs, if it needs anything. It is called
    # before the detector reads, so that a model that does not load is
    # reported as that.
    load: Callable[[], object] | None = None
    # The least score at which an answer of the detector counts. `read`
    # may return answers that are less sure than this.
    threshold: float = 0.0

    @property
    def available(self) -> bool:
        return all(model.ready() for model in self.models)


def patterns(name: str, regexes: Iterable[str], category: str = "contact") -> Detector:
    """A detector of what has a form: everything a pattern matches is of
    the category. A pattern describes the form of the data, never the words
    around it."""

    compiled = [re.compile(regex, re.IGNORECASE) for regex in regexes]
    return Detector(
        name,
        lambda text: [
            Found(match.start(), match.end(), category)
            for pattern in compiled
            for match in pattern.finditer(text)
        ],
    )


# Contacts that are written the same way everywhere: an e-mail address, a
# web address, a handle.
CONTACTS = patterns(
    "contact",
    [
        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
        r"https?://\S+|(?<!\w)www\.[\w./-]+",
        # A handle: not the second half of an e-mail address.
        r"(?<![\w.])@[A-Za-z][A-Za-z0-9_]{3,}",
    ],
)


def names_list(
    vocabulary: Vocabulary,
    reading: Callable[[str], Reading],
    name: str = "vocabulary",
) -> Detector:
    """Makes a detector of the names in a vocabulary.

    The detector finds every spelling of every entry that has a category,
    and claims that category for it. It says nothing about an entry
    without a category, because such an entry is not known to be personal
    data.

    A name in a text is rarely in the form in which the vocabulary has it,
    so the two are compared by their readings (`lexicon.agree`).
    `reading` returns the reading of a text in the language of the
    vocabulary (`lexicon.reading`)."""

    @lru_cache(maxsize=1)
    def index() -> tuple[dict[str, list[tuple[Reading, str]]], list[int]]:
        """The names by what the base form of their first word may be: for
        each such form, the names as (reading, category), in the order of
        the vocabulary. With them, the numbers of words that the names
        have, the largest first."""

        names: dict[str, list[tuple[Reading, str]]] = {}
        lengths: set[int] = set()
        for entry in vocabulary.entries:
            if entry.category is None:
                continue
            for spelling in entry.spellings:
                listed = reading(spelling)
                if listed:
                    lengths.add(len(listed))
                    for form in listed[0]:
                        names.setdefault(form, []).append((listed, entry.category))
        return names, sorted(lengths, reverse=True)

    def read(text: str) -> list[Found]:
        names, lengths = index()
        # A reading has the possible base forms of each word of WORD.
        words = list(WORD.finditer(text))
        forms = reading(text)
        found = []
        taken: set[int] = set()
        # The longer names first: a full name before its part.
        for length in lengths:
            for start in range(len(words) - length + 1):
                here = range(start, start + length)
                if not taken.isdisjoint(here):
                    continue
                category = next(
                    (
                        category
                        for form in sorted(forms[start])
                        for listed, category in names.get(form, ())
                        if agree(listed, forms[start : start + length])
                    ),
                    None,
                )
                if category is None:
                    continue
                # In lower case it is most likely not a name: a foundation
                # may be called "help needed", and the same words very often
                # mean what they say. A capital letter or an opening
                # quotation mark tells one from the other.
                first = words[start]
                before = text[max(0, first.start() - 1) : first.start()]
                if not first.group()[:1].isupper() and (not before or before not in "«\"„“"):
                    continue
                found.append(Found(first.start(), words[start + length - 1].end(), category))
                taken.update(here)
        return found

    return Detector(name, read)


# The score with which a detector speaks against a category. It outweighs
# two detectors that agree, because each of them scores at most 1. On the
# Russian corpus, where two detectors saw a name in a word that was spoken
# against, the word was a filler sound each time.
AGAINST = -2.0


def against(name: str, test: Callable[[str], bool], categories: Iterable[str] = CATEGORIES) -> Detector:
    """Makes a detector that only speaks against. Of every word that
    passes `test`, it says that the word is of none of `categories`.

    The detector looks at each run of characters between two spaces,
    because a claim covers such a run as a whole. It tests the run without
    the punctuation at its edges, and only if that is a single word
    (`text.WORD`): not a number, and not two words that are written
    together."""

    categories = tuple(categories)

    def read(text: str) -> list[Found]:
        return [
            Found(piece.start(), piece.end(), category, AGAINST)
            for piece in re.finditer(r"\S+", text)
            if WORD.fullmatch(word := bare(piece.group())) and test(word)
            for category in categories
        ]

    return Detector(name, read)


def fillers(is_filler: Callable[[str], bool], name: str = "filler") -> Detector:
    """Makes a detector that speaks against every category in each filler
    sound, because a filler is not personal data. `is_filler` says whether
    a word is a filler of the language (`lexicon.filler`)."""

    return against(name, is_filler)


# GLiNER, a model that finds in a text what it is asked for in words, in
# many languages: `urchade/gliner_multi-v2.1`, as exported for ONNX Runtime.
GLINER = Model(
    "gliner-multi-v2.1",
    {"onnx-community/gliner_multi-v2.1": ("onnx/model.onnx", "tokenizer.json")},
)


@lru_cache(maxsize=1)
def gliner_model():
    """GLiNER, loaded on first use from the program's own folder."""

    from alumenans.anonymization.gliner import load

    return load(GLINER.folder)


# A detector that asks GLiNER returns the answers that are at least this
# sure, also when its threshold is higher. The less sure answers cost nothing
# more, and with them other thresholds can be measured without asking the
# model again.
GLINER_LEAST = 0.3


def gliner(prompts: Mapping[str, str], threshold: float, name: str = "gliner") -> Detector:
    """A detector that asks GLiNER. `prompts` gives the category of what
    each prompt finds, and `threshold` is the threshold of the detector."""

    def read(text: str) -> list[Found]:
        return [
            Found(answer.start, answer.stop, prompts[answer.prompt], answer.score)
            for answer in gliner_model().read(text, list(prompts), min(threshold, GLINER_LEAST))
        ]

    return Detector(name, read, models=(GLINER,), load=gliner_model, threshold=threshold)
