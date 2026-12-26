"""English. Nothing here is measured yet."""

from alumenans.anonymization.detectors import CONTACTS, gliner
from alumenans.languages import Language
from alumenans.models import Model, Speech

# What GLiNER is asked to look for, and the category of each answer.
GLINER_PROMPTS = {
    "person's name": "person",
    "organization": "org",
    "school or university": "org",
    "country": "place:country",
    "region or state": "place:region",
    "city or town": "place:city",
    "district of a city": "place:district",
    "street address": "place:address",
    "age": "age",
    "date of birth": "birth",
}
# The Russian pack's, until it is measured on English recordings.
GLINER_THRESHOLD = 0.4

LANGUAGE = Language(
    code="en",
    same_letters={},
    fillers=frozenset({"uh", "um", "erm", "er", "ah", "eh", "hm", "mhm", "m", "uhuh"}),
    detectors=(CONTACTS, gliner(GLINER_PROMPTS, GLINER_THRESHOLD)),
    # The one English model of the speech package that gives the table
    # which confidence and other wordings are read from.
    speech=Speech(
        Model(
            "parakeet-ctc-0.6b",
            {"istupakov/parakeet-ctc-0.6b-onnx": ("config.json", "model.int8.onnx", "vocab.txt")},
        ),
        onnx_asr="nemo-parakeet-ctc-0.6b",
        quantization="int8",
    ),
    default_pseudonyms={
        "person": "Person",
        "org": "Organization",
        "contact": "[contact removed]",
        "age": "[age]",
        "birth": "[date of birth]",
        "other": "[hidden]",
        "place": "Place",
        "place:country": "Country",
        "place:region": "Region",
        "place:city": "City",
        "place:district": "District",
        "place:address": "Address",
        "speaker": "Speaker",
    },
)
