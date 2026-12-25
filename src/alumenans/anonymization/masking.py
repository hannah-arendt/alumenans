"""The interview as anonymized text.

Everything here is computed from the interview value when it is needed.
The words of each mention whose entity is masked are replaced by its
pseudonym, in the grammatical form of the words it stands for.

The text follows the language of the recording, not of the interface: a
speaker is called what that language calls one.
"""

from __future__ import annotations

from alumenans.document.interview import EntityId, Interview, Masked
from alumenans.document.transcript import Span, Turn, WordId, span_words, word_ranges
from alumenans.languages import Language
from alumenans.lexicon import base_forms
from alumenans.text import LETTERS, bare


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
            turn, first, last = transcript.locate(mention.span)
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


def text(interview: Interview, masks: dict[EntityId, str], language: Language, title: str) -> str:
    """The anonymized interview as plain text: the title, then a paragraph
    for each turn, its speaker in front, with an empty line between
    paragraphs. Where a topic begins, a paragraph of its own says so, with
    the time."""

    shown = replacements(interview, masks, language)
    paragraphs = [title]
    for turn in interview.transcript.turns:
        if turn.id in interview.topics:
            seconds = int(turn.start)
            clock = f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}"
            paragraphs.append(f"[{clock}] {interview.topics[turn.id]}".rstrip())
        speaker = speaker_label(interview, turn.speaker, masks, language)
        paragraphs.append(f"{speaker}: {turn_text(turn, shown)}")
    return "\n\n".join(paragraphs) + "\n"


def given_away(interview: Interview, language: Language, name: str) -> list[str]:
    """Returns the words of `name` that the interview masks, in the order
    in which they stand in `name`. `name` is a name for something that is
    given to other people, such as an exported file, so it must not
    contain such a word.

    The interview masks the words that name a masked entity: the words of
    each of its mentions, the real name of a speaker who is that entity,
    and the name that the user gave the entity. A word of `name` matches
    a masked word in any of its grammatical forms. An entity that is left
    visible gives nothing away.

    `name` is split into runs of letters, so "Anna-interview" and
    "Anna_2" both contain the word "Anna". A digit is never part of a
    word, so a number in `name` cannot match a masked age."""

    def forms(words: str) -> set[str]:
        return {form for word in LETTERS.findall(words) for form in base_forms(word, language)}

    masked = {
        entity.id: entity
        for entity in interview.entities.values()
        if isinstance(entity.decision, Masked)
    }
    hidden: set[str] = set()
    for entity in masked.values():
        hidden |= forms(entity.name or "")
    for mention in interview.mentions:
        if mention.entity in masked:
            hidden |= forms(" ".join(word.text for word in span_words(interview.transcript, mention.span)))
    for named in interview.speakers.values():
        if named.entity in masked:
            hidden |= forms(named.name)
    return [word for word in LETTERS.findall(name) if not hidden.isdisjoint(forms(word))]

