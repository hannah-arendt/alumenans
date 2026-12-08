"""The sources of findings that read a text with a model. Each returns
character ranges; `findings.detect` puts them together."""

from alumenans.detection.models import gliner_model, tagger

TYPE_MAP = {"PER": "person", "ORG": "org", "LOC": "place"}


# What GLiNER is asked to look for, and the category of each answer. A
# place is asked for by kind: the model tells a city from a country, and
# asked only for cities it does not find countries.
GLINER_LABELS = {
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
# a wrong finding costs the person one "not personal data". Measured in
# `docs/local/DETECTION-EXPERIMENT.md`, section 10.
GLINER_THRESHOLD = 0.4


def gliner_spans(text, labels=GLINER_LABELS, threshold=GLINER_THRESHOLD):
    """What GLiNER finds for the labels, each with the model's score."""
    model = gliner_model()
    out = []
    # Cut into pieces: the model can't digest a long text in one go.
    step = 1200
    for start in range(0, len(text), step):
        piece = text[start:start + step]
        for found in model.predict_entities(piece, list(labels), threshold=threshold):
            cat = labels.get(found["label"])
            if not cat:
                continue
            out.append({"start": start + found["start"],
                        "stop": start + found["end"],
                        "cat": cat, "by": "gliner",
                        "score": float(found["score"])})
    return out


def natasha_spans(text):
    """What the sentence parser considers a name, a title, a place."""

    from natasha import Doc

    segmenter, ner = tagger()
    doc = Doc(text)
    doc.segment(segmenter)
    doc.tag_ner(ner)

    found = []
    for span in doc.spans:
        category = TYPE_MAP.get(span.type)
        if not category:
            continue
        if len(text[span.start:span.stop].strip()) < 2:
            continue
        found.append(
            {
                "start": span.start,
                "stop": span.stop,
                "cat": category,
                "by": "natasha",
            }
        )
    return found
