"""The open interview as the frontend is told it: the turns to draw, the
anonymization key, and what was saved of the interview for others."""

from typing import Sequence

from alumenans import rendering
from alumenans.detection import groups
from alumenans.detection.groups import Group
from alumenans.document.interview import PERSONAL_DATA, Interview
from alumenans.document.transcript import Span, Turn, changed_turns, span_words
from alumenans.languages import Language
from alumenans.study.open_interview import OpenInterview, Update
from alumenans.text import bare


def report(update: Update, language: Language) -> dict:
    """Describes an update for the frontend.

    The reply holds the turns to draw again, and the order of all turns,
    which also says which turns are gone. What is small is sent whole: the
    topic marks as (turn, title), the names that the user gave the
    speakers as (speaker, name), and what stands in front of each
    speaker's turns in the anonymized text as (speaker, label).
    `anonymization` is what the anonymization tab shows, or None while
    the text has not been searched as it stands."""

    interview = update.after
    transcript = interview.transcript
    changed, _ = changed_turns(update.before.transcript, transcript)
    found = update.groups
    # Before the search the pseudonyms are those of the entities alone.
    masks = groups.masks(groups.groups(interview, (), language) if found is None else found)
    return {
        "revision": interview.revision,
        "order": [turn.id for turn in transcript.turns],
        "changed": [_turn(transcript.turn(turn_id)) for turn_id in changed],
        "topics": sorted(interview.topics.items()),
        "names": sorted((speaker, named.name) for speaker, named in interview.speakers.items()),
        "labels": sorted(
            (speaker, rendering.speaker_label(interview, speaker, masks, language))
            for speaker in {turn.speaker for turn in transcript.turns}
        ),
        "anonymization": None if found is None else _key(interview, found, language),
        # The tab of the step that undo, and redo, would take next.
        "undo": update.undo,
        "redo": update.redo,
        # The key of the group that the call was about, for the frontend to show.
        "about": update.about,
        # The tab to show, if undo or redo was asked where its step cannot be seen.
        "switch": update.switch,
    }


def export(interview: OpenInterview) -> dict:
    """Describes what was saved of the interview for others: the name
    that the saved files carry, the words of that name that would give
    away what the interview masks, and when and as which file the
    anonymized text was last saved, with whether the interview is still
    as it was then."""

    details = interview.details()
    return {
        "name": details.export_name,
        "leaks": interview.given_away(details.export_name),
        "saved": details.exported_at and {
            "at": details.exported_at,
            "file": details.exported_file,
            "current": details.exported_revision == interview.value.revision,
        },
    }


def _key(interview: Interview, found: Sequence[Group], language: Language) -> dict:
    """Describes the anonymization key: the groups in the order of the
    text, each with its places, and what the user said is not personal
    data, by wording. Spans are (first word, last word)."""

    transcript = interview.transcript
    shown = rendering.replacements(interview, groups.masks(found), language)
    dismissed: dict[str, list[Span]] = {}
    for dismissal in sorted(
        (dismissal for dismissal in interview.dismissals if dismissal.of == PERSONAL_DATA),
        key=lambda dismissal: transcript.positions[dismissal.span[0]],
    ):
        words = span_words(transcript, dismissal.span)
        dismissed.setdefault(bare(" ".join(word.text for word in words)), []).append(dismissal.span)
    return {
        "groups": [
            {
                "key": group.key,
                "at": group.at,
                "category": group.category,
                "name": groups.name(group, language),
                # Whether the person gave the name.
                "named": bool(group.entity and group.entity.name),
                # None for a group nobody saved.
                "decision": None if group.entity is None else "masked" if group.masked else "visible",
                # What it is masked under, or would be, and whether the person typed it.
                "pseudonym": group.pseudonym,
                "typed": bool(group.masked and group.entity.decision.pseudonym),
                "wordings": group.wordings,
                "places": [
                    {
                        "key": place.key,
                        "span": place.span,
                        "speaker": place.speaker,
                        "text": place.text,
                        "fixed": place.fixed,
                        # What stands in the text in its place, if it is masked.
                        "shown": (
                            (shown.get(place.span) if place.span else group.pseudonym)
                            if place.fixed and group.masked
                            else None
                        ),
                    }
                    for place in group.places
                ],
            }
            for group in found
        ],
        "dismissed": [{"text": text, "spans": spans} for text, spans in dismissed.items()],
    }



def _turn(turn: Turn) -> dict:
    return {
        "id": turn.id,
        "speaker": turn.speaker,
        "start": turn.start,
        "end": turn.end,
        "words": [
            {"id": word.id, "text": word.text, "start": word.start, "end": word.end}
            for word in turn.words
        ],
    }
