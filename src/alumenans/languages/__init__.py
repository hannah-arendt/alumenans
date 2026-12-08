"""Recording languages: what the program knows about each language that
interviews are recorded in.

A language pack is a subpackage here, named by the language's code. It
builds one `Language` and calls it `LANGUAGE`. Everything outside the
packs and the interface catalogs works for any language and gets the
`Language` it needs as an argument. `docs/local/LANGUAGE-PACKS.md` has the
design.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Callable, Mapping

if TYPE_CHECKING:
    from alumenans.detection.detectors import Detector
    from alumenans.models import Speech


# What a pack gives a default pseudonym for: each category of personal
# data, each kind of place, and a speaker. A default pseudonym is what is
# written into the text in place of a name of that category. One in
# brackets is used as it is; the others get a number ("Person 1").
PSEUDONYM_KEYS = (
    "person", "org", "contact", "age", "birth", "other",
    # The search finds a place; the person may say which kind it is.
    "place", "place:country", "place:region", "place:city", "place:district", "place:address",
    "speaker",
)


class UnknownLanguage(LookupError):
    """There is no pack for this code."""


@dataclass(frozen=True)
class Dictionary:
    """The words of a language. Both questions are asked about one word in
    key form (`alumenans.text.key`)."""

    # Whether this is a word of the language, in any of its forms.
    knows: Callable[[str], bool]
    # What the base form of the word may be, spelled as the dictionary
    # spells it. For a word the dictionary does not know these are guesses.
    base_forms: Callable[[str], frozenset[str]]


# Compared by identity: there is one value for each language.
@dataclass(frozen=True, eq=False)
class Language:
    # The code a study file names its language by: "ru".
    code: str
    # Letters that are compared as one, each mapped to the one it is taken
    # for.
    same_letters: Mapping[str, str]
    # Sounds that are not words, each in key form and in one spelling:
    # without hyphens and without a letter repeated.
    fillers: frozenset[str] = frozenset()
    # None for a language the program has no dictionary of.
    dictionary: Dictionary | None = None
    # Lists of words and names that ship with the language and that the
    # lexicon takes for words beside the dictionary's.
    vocabularies: tuple[Path, ...] = ()
    # What finds personal data in a text of the language. Which detectors,
    # and how many, is the pack's own choice.
    detectors: tuple[Detector, ...] = ()
    # A pseudonym in the form of the words it replaces: (pseudonym, text,
    # start, stop) gives the pseudonym as it should read in place of those
    # characters of the text. None for a language whose pseudonyms are
    # written as they are.
    in_form_of: Callable[[str, str, int, int], str] | None = None
    # The model that turns speech in the language into words. None for a
    # language the program cannot transcribe.
    speech: Speech | None = None
    # A default pseudonym for each of PSEUDONYM_KEYS. They are written
    # into the person's documents, so they are in the language of the
    # recording, whatever the language of the interface.
    default_pseudonyms: Mapping[str, str] = MappingProxyType({})


def get(code: str) -> Language:
    """The language with this code."""

    if not code.isidentifier():
        raise UnknownLanguage(code)
    try:
        pack = importlib.import_module(f"{__name__}.{code}")
    except ModuleNotFoundError as error:
        if error.name != f"{__name__}.{code}":
            raise
        raise UnknownLanguage(code) from None
    return pack.LANGUAGE
