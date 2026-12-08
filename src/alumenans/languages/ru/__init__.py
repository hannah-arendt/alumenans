"""Russian."""

from alumenans.languages import Dictionary, Language
from alumenans.languages.ru import dictionary

LANGUAGE = Language(
    code="ru",
    same_letters={"ё": "е"},
    fillers=frozenset({
        "а", "э", "о", "у", "и", "м", "х",
        "аэ", "эа", "аэа", "эм", "эмэ", "ам", "ум",
        "хм", "мхм", "мг", "мгм", "угу", "ага",
    }),
    dictionary=Dictionary(dictionary.knows, dictionary.base_forms),
)
