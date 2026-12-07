"""Weeding out false findings: a single word that the dictionary says is
not a noun or an adjective.

The recognizers take a capitalized verb, particle or interjection at the
start of a sentence for a name. Measured on the corpus, this one test
removes nearly every false finding that a longer list of rules did
(`docs/local/DETECTION-EXPERIMENT.md`, section 10.3)."""

import re

from alumenans.detection.morphology import morph_tools

_ENTITY_WORD = re.compile(r"[A-Za-zА-Яа-яЁё]+(?:-[A-Za-zА-Яа-яЁё]+)*")

# The parts of speech, in pymorphy3's names, that a name or a place is not.
_NON_ENTITY_POS = {
    "ADVB", "CONJ", "GRND", "INFN", "INTJ", "NPRO", "PRCL", "PREP", "VERB",
}


def _primary_pos(fragment):
    words = _ENTITY_WORD.findall(fragment)
    if len(words) != 1:
        return None
    try:
        _, pymorphy = morph_tools()
        parsed = pymorphy.parse(words[0])
        return parsed[0].tag.POS if parsed else None
    except Exception:
        return None


def keep_entity_span(text, span):
    """Whether what a source found in the text is kept as a finding."""

    fragment = text[span["start"]:span["stop"]].strip()
    if not fragment:
        return False
    return not (
        span["cat"].split(":")[0] in ("person", "place")
        and _primary_pos(fragment) in _NON_ENTITY_POS
    )
