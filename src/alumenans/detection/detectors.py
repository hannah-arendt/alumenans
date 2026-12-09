"""Detectors: what reads a text and says which of it looks like personal
data.

A language lists its own detectors (`Language.detectors`); nothing here
decides which a language has. This module holds the type and the pieces
that are not about any language, for a pack to use or not: the contact
patterns, a detector made from a list of names, and one that asks GLiNER.
"""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterable, Mapping, NamedTuple

from alumenans.models import Model, once_in_the_shared_cache
from alumenans.text import WORD


class Found(NamedTuple):
    """What a detector says of a piece of a text. A detector knows nothing
    of words and turns, so the piece is given in characters."""

    start: int
    stop: int
    # "person", "org", "place", "contact", "age", "birth". A place may say
    # its kind: "place:city".
    category: str
    # From 0 to 1: how sure the detector is; 1 for one that cannot say.
    # Below 0, it speaks against: this is not of that category.
    score: float = 1.0


@dataclass(frozen=True)
class Detector:
    # What a claim says it came from.
    name: str
    read: Callable[[str], list[Found]]
    # The models it needs. It can run when their files are there.
    models: tuple[Model, ...] = ()
    # Loads what it needs, if that takes long: called ahead of the first
    # search, so that the search does not wait.
    load: Callable[[], object] | None = None

    @property
    def available(self) -> bool:
        return self not in _unloadable and all(model.ready() for model in self.models)


# The detectors that failed to load in this process. A search leaves them
# out, as it leaves out one whose models are not there; `Loading` says why.
_unloadable: set[Detector] = set()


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


# A name of the list has at most this many words: trying every run of
# words of a text gets more expensive with each one more.
NAME_WORDS = 3


def names_list(
    path: Path,
    base_forms: Callable[[str], frozenset[str]],
    name: str = "public_names",
) -> Detector:
    """A detector of the names in a list.

    The list is a vocabulary (`alumenans.lexicon`): a name per line, other
    spellings after a comma. A heading between "===" is the category of
    the names under it, as the program writes it: "=== person ===". A line
    that begins with "---" is a comment.

    A name in a text is rarely in the form the list has it in, so the two
    are compared as the lexicon compares words: they are forms of one word
    when any of their possible base forms (`base_forms`) agree."""

    @lru_cache(maxsize=1)
    def index() -> dict[str, list]:
        """The names by what the base form of their first word may be: for
        each such form, the names as (the possible base forms of each word,
        the category), in the order of the list."""

        names: dict[str, list] = {}
        category = None
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("==="):
                category = line.strip("= ")
                continue
            if not line or line.startswith("---"):
                continue
            if category is None:
                raise ValueError(f"{path.name}: a name before the first heading has no category")
            for spelling in line.split(","):
                words = WORD.findall(spelling)
                if words and len(words) <= NAME_WORDS:
                    forms = tuple(base_forms(word) for word in words)
                    for form in forms[0]:
                        names.setdefault(form, []).append((forms, category))
        return names

    def read(text: str) -> list[Found]:
        names = index()
        words = list(WORD.finditer(text))
        forms = [base_forms(word.group()) for word in words]
        found = []
        taken: set[int] = set()
        # The longer names first: a full name before its part.
        for length in range(NAME_WORDS, 0, -1):
            for start in range(len(words) - length + 1):
                here = range(start, start + length)
                if not taken.isdisjoint(here):
                    continue
                category = next(
                    (
                        category
                        for form in sorted(forms[start])
                        for listed, category in names.get(form, ())
                        if len(listed) == length
                        and all(one & other for one, other in zip(listed, forms[start : start + length]))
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


# GLiNER, a model that finds in a text what it is asked for in words, in
# many languages. The second repository is the tokenizer it was built on.
GLINER = Model(
    "gliner-multi-v2.1",
    {
        "urchade/gliner_multi-v2.1": ("gliner_config.json", "model.safetensors"),
        "microsoft/mdeberta-v3-base": ("config.json", "tokenizer_config.json", "spm.model"),
    },
    as_cache=True,
    formerly=once_in_the_shared_cache,
)


_gliner_lock = threading.Lock()


def gliner_model():
    """GLiNER, loaded on first use from the program's own folder. One load
    at a time: two at once would hold the model in memory twice."""

    with _gliner_lock:
        return _load_gliner()


@lru_cache(maxsize=1)
def _load_gliner():
    from gliner import GLiNER

    repository = next(iter(GLINER.repositories))
    return GLiNER.from_pretrained(
        repository, cache_dir=GLINER.folder, local_files_only=True, low_cpu_mem_usage=True
    )


def gliner(prompts: Mapping[str, str], threshold: float, name: str = "gliner") -> Detector:
    """A detector that asks GLiNER. `prompts` gives the category of what
    each prompt finds; the model's answers under `threshold` are dropped."""

    def read(text: str) -> list[Found]:
        model = gliner_model()
        found = []
        # Cut into pieces: the model can't digest a long text in one go.
        step = 1200
        for start in range(0, len(text), step):
            for item in model.predict_entities(text[start : start + step], list(prompts), threshold=threshold):
                found.append(
                    Found(start + item["start"], start + item["end"], prompts[item["label"]], float(item["score"]))
                )
        return found

    return Detector(name, read, models=(GLINER,), load=gliner_model)


class Loading:
    """The detectors of a language, loaded ahead of the first search, in
    the background: a model takes long to load, and the window says so
    meanwhile. Nothing here reaches the network."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # "idle", then "models" while loading, then "done" or "failed".
        self.stage = "idle"
        self.error: str | None = None

    def start(self, language) -> None:
        with self._lock:
            if self.stage != "idle":
                return
            self.stage = "models"
        threading.Thread(target=self.run, args=(language,), daemon=True, name="detectors-loading").start()

    def run(self, language) -> None:
        for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
            os.environ[name] = "1"
        # One that fails is left out of the search, and the others still load.
        for detector in language.detectors:
            if detector.load and detector.available:
                try:
                    detector.load()
                except Exception as error:
                    _unloadable.add(detector)
                    self.error = str(error)[:300] or type(error).__name__
        self.stage = "failed" if self.error else "done"
