"""The sources of findings that read a text with a model or a parser. Each
returns character ranges; `findings.detect` puts them together."""

from alumenans.detection.models import gliner_model, tagger
from alumenans.detection.morphology import morph_tools
from alumenans.speech_noise import restore_span, smooth
from alumenans.vocative import morphology_checks as vocative_checks, vocative_spans

TYPE_MAP = {"PER": "person", "ORG": "org", "LOC": "place"}


GLINER_LABELS = {
    "имя человека": "person",
    "фамилия": "person",
    "название организации": "org",
    "учебное заведение": "org",
    "город или населённый пункт": "place",
    "адрес": "place",
    "возраст": "age",
    "дата рождения": "birth",
}


def gliner_spans(text):
    """GLiNER findings go into the doubtful layer: the model grabs too much,
    but it sees what is in neither the dictionary nor Natasha."""
    model = gliner_model()
    labels = list(GLINER_LABELS)
    out = []
    # Cut into pieces: the model can't digest a long text in one go.
    step = 1200
    for start in range(0, len(text), step):
        piece = text[start:start + step]
        for found in model.predict_entities(piece, labels, threshold=0.5):
            cat = GLINER_LABELS.get(found["label"])
            if not cat:
                continue
            out.append({"start": start + found["start"],
                        "stop": start + found["end"],
                        "cat": cat, "conf": "weak", "by": "gliner"})
    return out


def natasha_spans(text, by="natasha"):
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
                "conf": "strong",
                "by": by,
            }
        )
    return found


def false_start_spans(text):
    """Names lost to a slip of the tongue — a second pass over a clean copy.

    «Работать на с <имя>» ("to work on with <name>") — the person started
    «над» ("on"), changed their mind and said «с» ("with"). The parser loses
    the name on this, even though in the intact phrase it finds it
    confidently. The clean copy exists only for the sake of this parse; the
    transcript text does not change."""

    clean_text, offsets = smooth(text)
    if clean_text == text:
        return []
    restored = []
    for span in natasha_spans(clean_text, by="false-start"):
        piece = clean_text[span["start"]:span["stop"]]
        place = restore_span(span["start"], span["stop"], offsets)
        if place is None:
            continue
        # The finding may have taken in the spot the preposition was dropped
        # from. Then in the original text something else sits at these
        # boundaries, and it must not be taken: the wrong thing would be
        # replaced.
        if text[place[0]:place[1]] != piece:
            continue
        span["start"], span["stop"] = place
        restored.append(span)
    return restored


def vocative_name_spans(text):
    """Names used in address: «Миш», «Саш», «Кать» (truncated vocatives).

    The name parser knows «Мишу» (accusative of «Миша»), but not «Мишь». In
    interviews this is exactly how people call each other, and these names
    were remaining in the text after anonymisation."""

    try:
        _, pymorphy = morph_tools()
        checks = vocative_checks(pymorphy)
        return vocative_spans(
            text,
            is_vocative_form=checks[0],
            is_personal_name=checks[1],
        )
    except Exception:
        # The morphology dictionary is not required for the rest of the parse.
        return []
