"""Builds the frontend's dictionaries about the open interview: the turns, the
groups of personal data, and the export."""

from typing import Sequence

from alumenans.anonymization import groups, masking
from alumenans.anonymization.groups import Group
from alumenans.document.interview import Hint, Interview
from alumenans.document.transcript import Span, Turn, changed_turns, span_words
from alumenans.languages import Language
from alumenans.study.open_interview import OpenInterview, Update
from alumenans.text import bare


def report(update: Update, language: Language) -> dict:
    """Translates an update into the reply for the frontend.

    The reply holds the turns that differ between `before` and `after`,
    and the ids of all turns in order. From the order the frontend also
    learns which turns are gone. The smaller parts are sent whole: the
    topic marks as (turn, title), the real names of the speakers as
    (speaker, name), and the label of each speaker in the anonymized text
    as (speaker, label). `anonymization` describes the groups of personal
    data. It is None if the text has not been searched as it stands."""

    interview = update.after
    transcript = interview.transcript
    changed, _ = changed_turns(update.before.transcript, transcript)
    found = update.groups
    # Without a search, the pseudonyms are worked out from the saved entities alone.
    masks = groups.masks(groups.groups(interview, (), language) if found is None else found)
    return {
        "revision": interview.revision,
        "order": [turn.id for turn in transcript.turns],
        "changed": [_turn(transcript.turn(turn_id)) for turn_id in changed],
        "topics": sorted(interview.topics.items()),
        "names": sorted((speaker, named.name) for speaker, named in interview.speakers.items()),
        "labels": sorted(
            (speaker, masking.speaker_label(interview, speaker, masks, language))
            for speaker in {turn.speaker for turn in transcript.turns}
        ),
        "anonymization": None if found is None else _anonymization_key(interview, found, language),
        # The tab of the step that undo would take back, and the tab of
        # the step that redo would make again.
        "undo": update.undo_tab,
        "redo": update.redo_tab,
        # The key of the group that the step made or changed, for the frontend to select.
        "about": update.changed_group,
    }


def export(interview: OpenInterview) -> dict:
    """Describes the export of the interview: the name that its exported
    files carry, the words of that name that are masked in the interview
    (`leaks`), and the anonymized text that was last saved (`saved`). For
    the saved text it says when it was saved, as which file, and whether
    the interview is still as it was then."""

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


def _anonymization_key(interview: Interview, found: Sequence[Group], language: Language) -> dict:
    """Describes the anonymization key: the groups of personal data, in the
    order of the text, each with its occurrences. Also lists the spans that the
    user dismissed as not personal data, by their wording. A span is (first
    word, last word)."""

    transcript = interview.transcript
    shown = masking.replacements(interview, groups.masks(found), language)
    dismissed: dict[str, list[Span]] = {}
    for dismissal in sorted(
        (dismissal for dismissal in interview.dismissals if dismissal.of == Hint.PERSONAL_DATA),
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
                # Whether the user chose the name.
                "named": bool(group.entity and group.entity.name),
                # None for a group that is not saved.
                "decision": None if group.entity is None else "masked" if group.masked else "visible",
                # The pseudonym that the group is masked under, or would
                # be, and whether the user typed it.
                "pseudonym": group.pseudonym,
                "typed": bool(group.masked and group.entity.decision.pseudonym),
                "wordings": group.wordings,
                "occurrences": [
                    {
                        "key": occurrence.key,
                        "span": occurrence.span,
                        "speaker": occurrence.speaker,
                        "text": occurrence.text,
                        "fixed": occurrence.fixed,
                        # The text that replaces the occurrence in the
                        # anonymized text, if the occurrence is masked.
                        "shown": (
                            (shown.get(occurrence.span) if occurrence.span else group.pseudonym)
                            if occurrence.fixed and group.masked
                            else None
                        ),
                    }
                    for occurrence in group.occurrences
                ],
            }
            for group in found
        ],
        "dismissed": [{"text": text, "spans": spans} for text, spans in dismissed.items()],
    }



def _turn(turn: Turn) -> dict:
    """Describes a turn with its words."""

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
