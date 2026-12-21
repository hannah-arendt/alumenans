"""Operations on an interview: opening it, every edit to it, the
proofreading check, the search, and the decisions about personal data."""

from pathlib import Path

from alumenans.document.interview import Interview
from alumenans.document.transcript import from_machine_turns
from alumenans.i18n import t
from alumenans.lexicon import study_lexicon
from alumenans.open_interview import STAGES, OpenFindings, OpenInterview
from alumenans.operations.study import interview_of, listed, named
from alumenans.proofreading import check, shown
from alumenans.search import find_words
from alumenans.session import Open, Recording, Refused, Study, operation
from alumenans.storage.interview_store import (
    Details,
    InterviewFileError,
    InterviewStore,
    new_interview_path,
    safe_file_name,
)

# -- opening -------------------------------------------------------------------


def opened(study: Study, path: Path, recording: Recording | None) -> OpenInterview | None:
    """The interview in the file at `path`, ready to be worked on; None if
    the file holds no interview. The file is told where its recording is."""

    store = InterviewStore(path, study.secret)
    try:
        interview = store.load()
        details = store.details()
        if details is not None and details.language != study.language.code:
            raise InterviewFileError(t("project.other_language"))
        if interview is None:
            store.close()
            return None
        if recording is not None:
            store.remember_recording(recording.paths)
    except BaseException:
        store.close()
        raise
    return OpenInterview(store, interview, study.language)


def created(study: Study, recording: Recording, result: dict, name: str) -> OpenInterview:
    """The interview that a finished transcription of the recording makes.
    If an interview of the study has this recording, its work is replaced,
    and it keeps its name, unless one is given, the name its saved files
    carry, and the fact that its anonymized text was saved, of an interview
    that is not this one any more. Otherwise it gets a file of its own in the
    study's folder, and without a name is called after the recording."""

    had = interview_of(study, recording.first)
    path = had["project"] if had else new_interview_path(recording.first, study.folder)
    store = InterviewStore(path, study.secret)
    try:
        was = (store.details() if had else None) or Details()
        machine = from_machine_turns(result.get("turns") or [])
        store.create(
            machine,
            Details(
                recording=str(result.get("source_name") or ""),
                duration=float(result.get("duration") or 0.0),
                language=study.language.code,
                name=name or (had["name"] if had else recording.first.stem),
                export_name=was.export_name,
                # No revision of the new interview is the one that was saved.
                exported_revision=None if was.exported_at is None else -1,
                exported_at=was.exported_at,
                exported_file=was.exported_file,
            ),
        )
        store.remember_recording(recording.paths)
    except BaseException:
        store.close()
        raise
    return OpenInterview(store, Interview(transcript=machine), study.language)


@operation(Open)
def interview_view(state: Open):
    """The whole open interview, and the tab it was left on. The window
    asks when it sees an interview open that it does not hold."""

    details = state.interview.details()
    return {"stage": details.stage, "duration": details.duration, "transcript": state.interview.view()}


@operation(Open)
def interview_set_stage(state: Open, stage: str):
    """The tab the person is on now: the interview opens there next time,
    and the list of interviews says so."""

    if stage not in STAGES:
        raise ValueError(stage)
    state.interview.set_stage(stage)
    return {}


# -- editing the transcript ----------------------------------------------------
#
# Each replies with what the window has to redraw. If the window was showing
# an older transcript than the one held here, the reply is `stale` and
# carries the whole current one.


# A run of words, as the window sends it: its first and its last word.
Span = tuple[int, int]


@operation(Open)
def interview_retext(state: Open, revision: int, turn_id: int, text: str):
    return state.interview.retext(revision, turn_id, text)


@operation(Open)
def interview_split(state: Open, revision: int, turn_id: int, before: str, after: str):
    return state.interview.split(revision, turn_id, before, after)


@operation(Open)
def interview_replace(state: Open, revision: int, replacements: list[tuple[Span, str]]):
    """Each replacement is a span, as its first and last word, and the
    text to put in its place. All of them are one step."""

    return state.interview.replace(revision, replacements)


@operation(Open)
def interview_merge(state: Open, revision: int, turn_id: int):
    return state.interview.merge(revision, turn_id)


@operation(Open)
def interview_set_speaker(state: Open, revision: int, turn_id: int, speaker: int):
    return state.interview.set_speaker(revision, turn_id, speaker)


@operation(Open)
def interview_undo(state: Open, tab: str | None = None):
    """`tab` is the tab the person is in. If the step to take back was
    made in the other one, nothing changes and the reply says `switch`."""

    return state.interview.undo(tab)


@operation(Open)
def interview_redo(state: Open, tab: str | None = None):
    return state.interview.redo(tab)


@operation(Open)
def interview_set_topic(state: Open, revision: int, turn_id: int, title: str = ""):
    """A new topic begins at a turn; the title may be empty."""

    return state.interview.set_topic(revision, turn_id, title)


@operation(Open)
def interview_remove_topic(state: Open, revision: int, turn_id: int):
    return state.interview.remove_topic(revision, turn_id)


# -- proofreading --------------------------------------------------------------


@operation(Open)
def interview_check(state: Open):
    """Runs the proofreading checks on the transcript as it stands. The
    reply names the revision that was checked: the window may have moved
    on while the checks ran."""

    study = state.study
    value = state.interview.value
    with study.file() as store:
        remembered = "\n".join(store.words(study.id))
    found = check(value.transcript, study_lexicon(study.language, [remembered]), value.dismissals)
    return {"revision": value.revision, "flags": [shown(flag, value.transcript) for flag in found]}


@operation(Open)
def interview_dismiss(state: Open, revision: int, spans: list[Span], kind: str):
    """The person's "no" to what the program said about each of these
    runs of words: a kind of proofreading flag, or "personal_data"."""

    return state.interview.dismiss(revision, spans, kind)


# -- search --------------------------------------------------------------------


@operation(Open)
def interview_find(state: Open, query: str):
    """Where the words of the query stand in the transcript: each place as
    its turn's index and the indexes of its first and last word."""

    transcript = state.interview.value.transcript
    positions = transcript.positions
    return {
        "matches": [
            [*positions[first], positions[last][1]]
            for first, last in find_words(transcript, query, state.study.language)
        ]
    }


# -- anonymization: every reply carries what the tab shows ---------------------


@operation(Open)
def interview_anonymization(state: Open, fresh: bool = False):
    """What the anonymization tab shows. Searches the text for personal
    data first if it has changed since the last search, or if `fresh`."""

    return state.interview.anonymization(fresh)


@operation(Open)
def interview_mask(state: Open, revision: int, group: str, pseudonym: str | None = None):
    """Masks a group of the key: under the pseudonym the person typed, or
    with none under the one it had or the one that is worked out."""

    return state.interview.mask(revision, group, pseudonym)


@operation(Open)
def interview_leave_visible(state: Open, revision: int, group: str):
    return state.interview.leave_visible(revision, group)


@operation(Open)
def interview_take_in(state: Open, revision: int, group: str):
    """Fixes the new places a saved group shows in it."""

    return state.interview.take_in(revision, group)


@operation(Open)
def interview_set_category(state: Open, revision: int, group: str, category: str):
    return state.interview.set_category(revision, group, category)


@operation(Open)
def interview_join_entities(state: Open, revision: int, group: str, into: str):
    """Two groups are one; `into` keeps its category and its decision."""

    return state.interview.join(revision, group, into)


@operation(Open)
def interview_rename(state: Open, revision: int, group: str, name: str = ""):
    """The person's own name for a group; a blank one gives it back the
    name taken from the text."""

    return state.interview.rename(revision, group, name)


@operation(Open)
def interview_move_out(state: Open, revision: int, place: str):
    """Moves a place out of its group. It is free again: the reply's key
    says where it shows now."""

    return state.interview.move_out(revision, place)


@operation(Open)
def interview_move_place(state: Open, revision: int, place: str, into: str):
    """Puts a place into the group `into`."""

    return state.interview.move_place(revision, place, into)


@operation(Open)
def interview_mark(state: Open, revision: int, span: Span, category: str):
    return state.interview.mark(revision, span, category)


@operation(Open)
def interview_restore(state: Open, revision: int, spans: list[Span]):
    """Takes back the "not personal data" said about these runs of words."""

    return state.interview.restore(revision, spans)


@operation(Open)
def interview_name_speaker(state: Open, revision: int, speaker: int, name: str = ""):
    return state.interview.name_speaker(revision, speaker, name)


# -- export: what is saved of the interview for others -------------------------
#
# Each replies with `export`: the name the saved files carry, the words of
# that name that the interview masks (`leaks`), and what was saved, if
# anything (`saved`: when, under what file name, and whether the interview
# is still as it was then).


@operation(Open)
def interview_export(state: Open):
    """What the export tab shows. An interview that has no name for export
    yet gets one the program makes up, and never the name it is worked on
    under: that one may well be the respondent's."""

    interview = state.interview
    if not interview.details().export_name:
        listed(state.study)
        taken = {entry["export_name"] or entry["name"] for entry in state.study.listing["interviews"]}
        number = 1
        while t("export.default_name", n=number) in taken:
            number += 1
        interview.set_export_name(t("export.default_name", n=number))
    return {"export": interview.export()}


@operation(Open)
def interview_set_export_name(state: Open, name: str):
    state.interview.set_export_name(named(name))
    return {"export": state.interview.export()}


@operation(Open)
def interview_save_text(state: Open, *, window):
    """Saves the anonymized interview as plain text, where the person says.
    Refused while a place the search found is undecided."""

    interview = state.interview
    name = interview.details().export_name
    if not name:
        raise Refused(t("export.name_needed"))
    try:
        text, revision = interview.anonymized_text(name)
    except OpenFindings as left:
        raise Refused(t("project.unresolved", count=left.count)) from None
    target = window.ask(
        "save",
        directory=str(state.study.folder),
        save_filename=f"{safe_file_name(name) or 'interview'}-anonymized.txt",
        file_types=(t("api.filetype_text"),),
    )
    if target is None:
        return {"cancelled": True, "export": interview.export()}
    if not target.suffix:
        target = target.with_suffix(".txt")
    try:
        target.write_text(text, encoding="utf-8")
    except OSError as error:
        raise Refused(t("export.save_failed", error=error)) from None
    interview.remember_export(revision, target.name)
    return {"cancelled": False, "export": interview.export()}
