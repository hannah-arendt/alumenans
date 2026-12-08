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


def can_be_a_name(wording):
    """Whether these words can be the name of a person or a place: not
    when they are one word that the dictionary reads first as a verb, a
    particle and so on. Several words always can."""

    words = _ENTITY_WORD.findall(wording)
    if len(words) != 1:
        return True
    try:
        _, pymorphy = morph_tools()
        parsed = pymorphy.parse(words[0])
    except Exception:
        return True
    return not parsed or parsed[0].tag.POS not in _NON_ENTITY_POS
