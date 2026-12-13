"""The interview as anonymized text.

Everything here is computed from the interview value when it is needed.
The words of each mention whose entity is masked are replaced by its
pseudonym, in the grammatical form of the words it stands for.

The text follows the language of the recording, not of the interface: a
speaker is called what that language calls one.
"""

from __future__ import annotations

from alumenans.document.interview import EntityId, Interview
from alumenans.document.transcript import Span, Turn, WordId, word_ranges
from alumenans.languages import Language
from alumenans.text import bare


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
