"""The interview as text: for the screen, the saved file and the export.

Everything here is computed from the interview value when it is needed.
With `anonymized`, the words of each mention whose entity is masked are
replaced by its pseudonym, in the grammatical form of the words it stands
for; without, the text is the person's own.

The text itself follows the language of the recording, not of the
interface: a speaker is called what that language calls one. What is said
to the researcher around it, such as the warning in the key file, is in the
interface language.
"""

from __future__ import annotations

from alumenans.detection import groups
from alumenans.document.interview import EntityId, Interview
from alumenans.document.transcript import Span, Turn, WordId, span_words, word_ranges
from alumenans.i18n import t
from alumenans.languages import Language
from alumenans.text import bare


def masks(interview: Interview, language: Language) -> dict[EntityId, str]:
    """The pseudonym of each entity that is masked, in its base form, when
    no finding is left undecided."""

    return groups.masks(groups.groups(interview, (), language))


def replacements(
    interview: Interview, masks: dict[EntityId, str], language: Language
) -> dict[Span, str]:
    """For each mention that is masked, what stands in place of its words;
    `masks` are the pseudonyms of the masked entities.

    The pseudonym is put into the form of the words it replaces, if the
    language says how: "called Maria" and "Maria called" may need
    different forms. A pseudonym in brackets is a fixed text and stays as
    it is. Punctuation at the outer edges of the words is kept around the
    replacement."""

    transcript = interview.transcript
    masked: dict[int, list[tuple[int, int, Span, str]]] = {}
    for mention in interview.mentions:
        pseudonym = masks.get(mention.entity)
        if pseudonym:
            turn, first = transcript.positions[mention.span[0]]
            _, last = transcript.positions[mention.span[1]]
            masked.setdefault(turn, []).append((first, last, mention.span, pseudonym))

    shown = {}
    for turn_index, mentions in masked.items():
        turn = transcript.turns[turn_index]
        ranges = word_ranges(turn)
        for first, last, span, pseudonym in mentions:
            if language.in_form_of and not pseudonym.startswith("["):
                pseudonym = language.in_form_of(pseudonym, turn.text, ranges[first][0], ranges[last][1])
            opening, _ = _edges(turn.words[first].text)
            _, closing = _edges(turn.words[last].text)
            shown[span] = opening + pseudonym + closing
    return shown


def _edges(word: str) -> tuple[str, str]:
    """The punctuation before and after a word's letters."""

    core = bare(word)
    start = word.find(core) if core else len(word)
    return word[:start], word[start + len(core) :]


def turn_text(turn: Turn, shown: dict[Span, str]) -> str:
    """A turn's text with the replacements of `shown` in place of their
    words. With none, it is the turn's own text."""

    ends: dict[WordId, tuple[WordId, str]] = {first: (last, text) for (first, last), text in shown.items()}
    parts = []
    until = None
    for word in turn.words:
        if until is None:
            last, text = ends.get(word.id, (None, word.text))
            parts.append(text)
            until = last
        if word.id == until:
            until = None
    return " ".join(parts)


def speaker_label(
    interview: Interview, speaker: int, masks: dict[EntityId, str], language: Language
) -> str:
    """What stands in front of a speaker's turns: the pseudonym of the
    entity that the speaker's name is, or the name itself while that entity
    is not masked. A speaker nobody named is numbered."""

    named = interview.speakers.get(speaker)
    if named is None:
        return f"{language.default_pseudonyms['speaker']} {speaker}"
    return masks.get(named.entity) or named.name


def turns_for_export(interview: Interview, language: Language) -> list[dict]:
    """The anonymized turns as the export for the team holds them."""

    shown = replacements(interview, masks(interview, language), language)
    return [
        {
            "id": turn.id,
            "ordinal": ordinal,
            "speaker": turn.speaker,
            "start": turn.start,
            "end": turn.end,
            "text": turn_text(turn, shown),
        }
        for ordinal, turn in enumerate(interview.transcript.turns)
    ]


def format_timecode(seconds: float) -> str:
    value = max(0, int(round(float(seconds))))
    hours, remainder = divmod(value, 3600)
    minutes, rest = divmod(remainder, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{rest:02d}"
    return f"{minutes:02d}:{rest:02d}"


def transcript_text(interview: Interview, anonymized: bool, language: Language) -> str:
    """The transcript as a text file: a paragraph for each run of turns by
    one speaker, starting with the speaker's name, and the time in
    brackets on a line of its own where a topic begins."""

    masked = masks(interview, language) if anonymized else {}
    shown = replacements(interview, masked, language)
    blocks: list[str] = []
    speaker = None
    for turn in interview.transcript.turns:
        text = turn_text(turn, shown)
        if turn.id in interview.topics:
            blocks.append(f"[{format_timecode(turn.start)}]")
            speaker = None
        if turn.speaker == speaker:
            blocks[-1] += " " + text
        else:
            blocks.append(f"{speaker_label(interview, turn.speaker, masked, language)}: {text}")
            speaker = turn.speaker
    return "\n\n".join(blocks)


def key(interview: Interview, language: Language) -> list[tuple[str, list[str]]]:
    """What undoes the anonymization: each pseudonym with the distinct
    wordings it replaced, the speakers' names first and then in the order
    of the text."""

    rows: dict[str, list[str]] = {}
    masked = masks(interview, language)
    for entity, wordings in wordings_by_entity(interview).items():
        pseudonym = masked.get(entity)
        if pseudonym:
            known = rows.setdefault(pseudonym, [])
            known.extend(wording for wording in wordings if wording not in known)
    return list(rows.items())


def wordings_by_entity(interview: Interview) -> dict[EntityId, list[str]]:
    """How each entity is called: the names of the speakers it is, and the
    distinct wordings of its mentions in the order of the text."""

    transcript = interview.transcript
    called: dict[EntityId, list[str]] = {}
    for _, named in sorted(interview.speakers.items()):
        if named.entity is not None:
            called.setdefault(named.entity, []).append(named.name)
    for mention in sorted(interview.mentions, key=lambda mention: transcript.positions[mention.span[0]]):
        wording = bare(" ".join(word.text for word in span_words(transcript, mention.span)))
        wordings = called.setdefault(mention.entity, [])
        if wording not in wordings:
            wordings.append(wording)
    return called


def key_text(interview: Interview, language: Language) -> str:
    """The key as the text of the file that is kept under a password. The
    warning and the column names are in the interface language."""

    rows = [
        f"{number}\t{pseudonym}\t{' | '.join(wordings)}"
        for number, (pseudonym, wordings) in enumerate(key(interview, language), start=1)
    ]
    header = f"№\t{t('key.column_pseudonym')}\t{t('key.column_original')}"
    return "\n".join([t("key.warning"), "", header, *rows])
