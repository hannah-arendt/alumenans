"""The interview as text: for the screen, the saved file and the export.

Everything here is computed from the interview value when it is needed.
With `anonymized`, the words of each mention whose entity has a pseudonym
are replaced by that pseudonym, in the grammatical form of the words it
stands for; without, the text is the person's own.

The text itself follows the language of the recording, not of the
interface: «Спикер 2». What is said to the researcher around it, such as
the warning in the key file, is in the interface language.
"""

from __future__ import annotations

from alumenans.detection.morphology import grammar_of, inflect_word
from alumenans.document.interview import Interview
from alumenans.document.transcript import Span, Turn, WordId, bare, span_words, word_ranges
from alumenans.i18n import t
from alumenans.proofreading import format_timecode


def replacements(interview: Interview) -> dict[Span, str]:
    """For each mention that is masked, what stands in place of its words.

    The pseudonym is put into the case and number of the words it
    replaces, which are read from the sentence: "called Maria" and "Maria
    called" need different forms. A pseudonym in brackets is a fixed text
    and stays as it is. Punctuation at the outer edges of the words is
    kept around the replacement."""

    transcript = interview.transcript
    masked: dict[int, list[tuple[int, int, Span, str]]] = {}
    for mention in interview.mentions:
        pseudonym = interview.entities[mention.entity].pseudonym
        if pseudonym:
            turn, first = transcript.positions[mention.span[0]]
            _, last = transcript.positions[mention.span[1]]
            masked.setdefault(turn, []).append((first, last, mention.span, pseudonym))

    shown = {}
    for turn_index, mentions in masked.items():
        turn = transcript.turns[turn_index]
        ranges = word_ranges(turn)
        places = [{"start": ranges[first][0], "stop": ranges[last][1]} for first, last, _, _ in mentions]
        grammar_of(turn.text, places)
        for (first, last, span, pseudonym), place in zip(mentions, places):
            if "gram" in place and not pseudonym.startswith("["):
                pseudonym = inflect_word(pseudonym, place["gram"])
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


def speaker_label(interview: Interview, speaker: int) -> str:
    return interview.speaker_labels.get(speaker) or f"Спикер {speaker}"


def turns_for_export(interview: Interview) -> list[dict]:
    """The anonymized turns as the export for the team holds them."""

    shown = replacements(interview)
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


def transcript_text(interview: Interview, anonymized: bool) -> str:
    """The transcript as a text file: a paragraph for each run of turns by
    one speaker, starting with the speaker's name, and the time in
    brackets on a line of its own where a topic begins."""

    shown = replacements(interview) if anonymized else {}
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
            blocks.append(f"{speaker_label(interview, turn.speaker)}: {text}")
            speaker = turn.speaker
    return "\n\n".join(blocks)


def key(interview: Interview) -> list[tuple[str, list[str]]]:
    """What undoes the anonymization: each pseudonym with the distinct
    wordings it replaced, in the order of the text."""

    transcript = interview.transcript
    rows: dict[str, list[str]] = {}
    for mention in sorted(interview.mentions, key=lambda mention: transcript.positions[mention.span[0]]):
        pseudonym = interview.entities[mention.entity].pseudonym
        if pseudonym:
            wording = bare(" ".join(word.text for word in span_words(transcript, mention.span)))
            wordings = rows.setdefault(pseudonym, [])
            if wording not in wordings:
                wordings.append(wording)
    return list(rows.items())


def key_text(interview: Interview) -> str:
    """The key as the text of the file that is kept under a password. The
    warning and the column names are in the interface language."""

    rows = [
        f"{number}\t{pseudonym}\t{' | '.join(wordings)}"
        for number, (pseudonym, wordings) in enumerate(key(interview), start=1)
    ]
    header = f"№\t{t('key.column_pseudonym')}\t{t('key.column_original')}"
    return "\n".join([t("key.warning"), "", header, *rows])
