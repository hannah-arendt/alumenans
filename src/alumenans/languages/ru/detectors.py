"""What finds personal data in Russian text, beyond the shared pieces."""

from functools import lru_cache

from alumenans.anonymization.detectors import Found, patterns
from alumenans.languages.ru.dictionary import analyzer
from alumenans.languages.ru.embedding import embedding

# What GLiNER is asked to look for, and the category of each answer. A
# place is asked for by kind: the model tells a city from a country, and
# asked only for cities it does not find countries.
GLINER_PROMPTS = {
    "имя человека": "person",
    "фамилия": "person",
    "название организации": "org",
    "учебное заведение": "org",
    "страна": "place:country",
    "регион или область": "place:region",
    "город или населённый пункт": "place:city",
    "район города": "place:district",
    "адрес": "place:address",
    "возраст": "age",
    "дата рождения": "birth",
}

# How sure GLiNER has to be. The search favours finding over being right:
# a wrong finding costs the person one "not personal data". Measured on
# the corpus (`python tools/corpus.py detectors`).
GLINER_THRESHOLD = 0.4

# Contacts and numbers as Russia writes them.
RUSSIAN_CONTACTS = patterns(
    "russian_contact",
    [
        # A page of the VK network, written without "https://".
        r"(?<![\w/])(?:вк|vk)\.[\w./-]+",
        # A phone number.
        r"(?:\+7|(?<!\w)8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}(?!\w)",
        # SNILS, the social insurance number.
        r"(?<!\w)\d{3}-\d{3}-\d{3}[\s-]?\d{2}(?!\w)",
        # INN, the taxpayer number, and the passport number. Both match on
        # a word before the number, which a pattern should not do.
        r"(?<!\w)ИНН[\s№:]*\d{10,12}(?!\w)",
        r"(?<!\w)паспорт[а-яё]*[\s№:]*\d{2}\s?\d{2}\s?\d{6}(?!\w)",
    ],
)

@lru_cache(maxsize=1)
def natasha_models():
    """Natasha's sentence splitter and recognizer, loaded on first use.
    Their files ship inside the package."""

    from natasha import NewsNERTagger, Segmenter

    return Segmenter(), NewsNERTagger(embedding())


NATASHA_CATEGORIES = {"PER": "person", "ORG": "org", "LOC": "place"}


def natasha(text: str) -> list[Found]:
    """What Natasha, a recognizer of names in Russian sentences, takes for
    a person, an organization or a place. It gives no score."""

    from natasha import Doc

    segmenter, recognizer = natasha_models()
    doc = Doc(text)
    doc.segment(segmenter)
    doc.tag_ner(recognizer)
    return [
        Found(span.start, span.stop, NATASHA_CATEGORIES[span.type])
        for span in doc.spans
        if span.type in NATASHA_CATEGORIES and len(text[span.start : span.stop].strip()) >= 2
    ]


# The parts of speech, in pymorphy3's names, that a name is not.
NOT_A_NAME = frozenset({"ADVB", "CONJ", "GRND", "INFN", "INTJ", "NPRO", "PRCL", "PREP", "VERB"})


@lru_cache(maxsize=100_000)
def not_a_name(word: str) -> bool:
    """Whether the most likely part of speech of the word, according to
    the dictionary, is one that a name cannot be (`NOT_A_NAME`). Neither
    the case of the word nor its position in the sentence matters.

    The recognizers often take a pronoun, a verb or an interjection for
    the name of a person. The opposite test would be of no use: most nouns
    are not personal data."""

    parsed = analyzer().parse(word)
    return bool(parsed) and parsed[0].tag.POS in NOT_A_NAME
