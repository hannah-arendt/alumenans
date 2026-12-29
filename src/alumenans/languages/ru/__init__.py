"""Russian."""

from pathlib import Path

from alumenans import lexicon
from alumenans.anonymization.detectors import CONTACTS, Detector, against, fillers, gliner, names_list
from alumenans.languages import Dictionary, Language
from alumenans.models import Model, Speech
from alumenans.languages.ru import detectors, dictionary, forms

# People and organizations from the Russian NGO sector.
# The proper place for this vocabulary is a community repository,
# but we don't have those yet, so for now it's attached to the Russian pack.
RU_NGO = lexicon.read_vocabulary(Path(__file__).with_name("ru-ngo.txt"))

LANGUAGE = Language(
    code="ru",
    same_letters={"ё": "е"},
    fillers=frozenset({
        "а", "э", "о", "у", "и", "м", "х",
        "аэ", "эа", "аэа", "эм", "эмэ", "ам", "ум",
        "хм", "мхм", "мг", "мгм", "угу", "ага",
    }),
    dictionary=Dictionary(dictionary.knows, dictionary.base_forms),
    vocabularies=(RU_NGO,),
    detectors=(
        CONTACTS,
        detectors.RUSSIAN_CONTACTS,
        Detector("natasha", detectors.natasha, load=detectors.natasha_models),
        names_list(RU_NGO, lambda text: lexicon.reading(text, LANGUAGE)),
        gliner(detectors.GLINER_PROMPTS, detectors.GLINER_THRESHOLD),
        against("part_of_speech", detectors.not_a_name, ("person", "place")),
        fillers(lambda word: lexicon.filler(word, LANGUAGE) is not None),
    ),
    in_form_of=forms.in_form_of,
    speech=Speech(
        Model(
            "gigaam-v3-e2e-ctc",
            {"istupakov/gigaam-v3-onnx": ("config.json", "v3_e2e_ctc.int8.onnx", "v3_e2e_ctc_vocab.txt")},
        ),
        onnx_asr="gigaam-v3-e2e-ctc",
        quantization="int8",
    ),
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
        "speaker": "Собеседник",
    },
)
