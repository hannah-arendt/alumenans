"""The Russian dictionary: pymorphy3."""

import threading
from functools import lru_cache

_analyzer = None
_lock = threading.Lock()


def analyzer():
    """pymorphy3, loaded on first use."""

    global _analyzer
    with _lock:
        if _analyzer is None:
            import pymorphy3

            _analyzer = pymorphy3.MorphAnalyzer()
    return _analyzer


@lru_cache(maxsize=100_000)
def knows(word: str) -> bool:
    return bool(analyzer().word_is_known(word))


@lru_cache(maxsize=100_000)
def base_forms(word: str) -> frozenset[str]:
    """Every guess pymorphy3 makes. For a word it does not know, such as
    most names, the first guess for a name in an oblique case is often not
    the first guess for the name itself, so all are given."""

    return frozenset(parse.normal_form for parse in analyzer().parse(word))
