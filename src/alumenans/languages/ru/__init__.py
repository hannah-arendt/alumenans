"""Russian."""

from pathlib import Path

from alumenans import lexicon
from alumenans.detection.detectors import CONTACTS, Detector, gliner, names_list
from alumenans.languages import Dictionary, Language
from alumenans.languages.ru import detectors, dictionary, forms

# People and organizations that are publicly known. The list was made by
# and for one community of researchers; its real place is not the language
# (`docs/local/TODO.md`).
PUBLIC_NAMES = Path(__file__).with_name("public-names.txt")

LANGUAGE = Language(
    code="ru",
    same_letters={"ё": "е"},
    fillers=frozenset({
        "а", "э", "о", "у", "и", "м", "х",
        "аэ", "эа", "аэа", "эм", "эмэ", "ам", "ум",
        "хм", "мхм", "мг", "мгм", "угу", "ага",
    }),
    dictionary=Dictionary(dictionary.knows, dictionary.base_forms),
    vocabularies=(PUBLIC_NAMES,),
    detectors=(
        CONTACTS,
        detectors.RUSSIAN_CONTACTS,
        Detector("natasha", detectors.natasha),
        names_list(PUBLIC_NAMES, lambda word: lexicon.base_forms(word, LANGUAGE)),
        gliner(detectors.GLINER_PROMPTS, detectors.GLINER_THRESHOLD),
        Detector("part_of_speech", detectors.part_of_speech),
    ),
    in_form_of=forms.in_form_of,
    default_pseudonyms={
        "person": "Персона",
        "org": "Организация",
        "contact": "[контакт удалён]",
        "age": "[возраст]",
        "birth": "[дата рождения]",
        "other": "[скрыто]",
        "place": "Место",
        "place:country": "Страна",
        "place:region": "Регион",
        "place:city": "Город",
        "place:district": "Район",
        "place:address": "Адрес",
        "speaker": "Спикер",
    },
)
