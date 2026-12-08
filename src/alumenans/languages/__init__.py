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
from typing import Mapping


class UnknownLanguage(LookupError):
    """There is no pack for this code."""


@dataclass(frozen=True)
class Language:
    # The code a study file names its language by: "ru".
    code: str
    # Letters that are compared as one, each mapped to the one it is taken
    # for.
    same_letters: Mapping[str, str]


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
