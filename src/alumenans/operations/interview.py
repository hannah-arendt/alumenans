"""Operations on an interview: opening it, every edit to it, the
proofreading check, the decisions about personal data, and what is saved
out of it."""

import json
import logging
import re
import time
from pathlib import Path

from alumenans import file_names, rendering
from alumenans.document.interview import Interview
from alumenans.document.transcript import from_machine_turns
from alumenans.i18n import t
from alumenans.interview_name import parse_interview_name
from alumenans.lexicon import in_dictionary, study_lexicon
from alumenans.open_interview import OpenFindings, OpenInterview
from alumenans.operations.application import researcher_name
from alumenans.proofreading import check, shown
from alumenans.session import WITH_STUDY, Chosen, Moved, Open, Refused, Study, Unlocked, operation, transition
from alumenans.storage.exchange import build_export, export_name
from alumenans.storage.interview_store import (
    INTERVIEW_SUFFIX,
    Details,
    InterviewFileError,
    InterviewStore,
    interview_path_for,
    interview_stem,
)
from alumenans.storage.secret_zip import make_secret_zip

log = logging.getLogger(__name__)

# -- opening -------------------------------------------------------------------


def _opened(study: Study, path, transcription=None) -> tuple[OpenInterview, dict] | None:
    """The interview in the file at `path`, ready to be worked on, and what
    the window shows of it; None if the file holds no interview. With
    `transcription`, a transcription result and the interview's details,
    the file is started anew from them."""

    store = InterviewStore(path, study.secret)
    try:
        if transcription is not None:
            result, details = transcription
            machine = from_machine_turns(result.get("turns") or [])
            store.create(machine, details)
            interview = Interview(transcript=machine)
        else:
            interview = store.load()
            details = store.details()
            if details is not None and details.language != study.language.code:
                raise InterviewFileError(t("project.other_language"))
        if interview is None:
            store.close()
            return None
    except BaseException:
        store.close()
        raise
    opened = OpenInterview(store, interview, study.language)
    return opened, {
        "recording": details.recording,
        "duration": details.duration,
        "guide": details.guide,
        "notes": details.notes,
        "transcript": opened.view(),
    }


@transition(Chosen, Open)
def interview_create(state, guide="", notes="", *, shell):
    """Starts the work on the chosen recording from the transcription
    that has just finished."""

    result = shell.transcriber.status().get("result")
    if state.recording is None or not result:
        raise Refused(t("api.no_source_audio"))
    path = interview_path_for(state.recording.first, state.study.folder)
    details = Details(
        recording=str(result.get("source_name") or ""),
        duration=float(result.get("duration") or 0.0),
        guide=str(guide or ""),
        notes=str(notes or ""),
        language=state.study.language.code,
    )
    interview, view = _opened(state.study, path, (result, details))
    return Moved(Open(state.study, interview, state.recording), {"state": view, "path": str(path)})


@transition()
def interview_load(state):
    """Opens the work saved for the chosen recording, if there is any."""

    recording = getattr(state, "recording", None)
    if recording is None:
        # An interview open without its recording is closed, as any is.
        return Moved(Unlocked(state.study), {"state": None}) if isinstance(state, Open) else {"state": None}
    path = interview_path_for(recording.first, state.study.folder)
    if not path.is_file():
        return Moved(Chosen(state.study, recording), {"state": None})
    opened = _opened(state.study, path)
    if opened is None:
        return Moved(Chosen(state.study, recording), {"state": None, "path": str(path)})
    interview, view = opened
    return Moved(Open(state.study, interview, recording), {"state": view, "path": str(path)})


@transition(*WITH_STUDY)
def interview_open(state, path="", *, shell):
    """Opens the work on an interview whose recording no longer exists.

    A recording is deleted as soon as the interview has been processed.
    The transcript and the anonymization key outlive it, and the person
    must be able to get to them without the audio."""

    target = Path(str(path or "")).expanduser()
    if not target.is_file():
        raise Refused(t("api.work_file_not_found"))
    # The secret belongs to the study: a file from elsewhere won't open
    # with it, and would be saved outside the study.
    if target.parent.resolve() != Path(state.study.folder).resolve():
        raise Refused(t("api.work_outside_study"))
    if shell.transcribing():
        raise Refused(t("api.stop_transcription_first"))
    shell.transcriber.reset()
    opened = _opened(state.study, target)
    if opened is None:
        return Moved(Unlocked(state.study), {"state": None, "path": str(target), "audio": False})
    interview, view = opened
    return Moved(Open(state.study, interview, None), {"state": view, "path": str(target), "audio": False})


@operation(Open)
def interview_save_context(state, guide="", notes=""):
    """Saves the guide and the notes the person wrote for this interview."""

    state.interview.save_context(str(guide or ""), str(notes or ""))
    return {}


# -- editing the transcript ----------------------------------------------------
#
# Each replies with what the window has to redraw. If the window was showing
# an older transcript than the one held here, the reply is `stale` and
# carries the whole current one.


def _spans(spans):
    """Runs of words as the window sends them, each a first and a last word."""

    return [(first, last) for first, last in spans]


@operation(Open)
def interview_retext(state, revision, turn_id, text, continues=False):
    return state.interview.retext(revision, turn_id, str(text), bool(continues))


@operation(Open)
def interview_split(state, revision, turn_id, before, after):
    return state.interview.split(revision, turn_id, str(before), str(after))


@operation(Open)
def interview_replace(state, revision, replacements):
    """Each replacement is a span, as its first and last word, and the
    text to put in its place. All of them are one step."""

    return state.interview.replace(
        revision, [((first, last), str(text)) for (first, last), text in replacements]
    )


@operation(Open)
def interview_merge(state, revision, turn_id):
    return state.interview.merge(revision, turn_id)


@operation(Open)
def interview_set_speaker(state, revision, turn_id, speaker):
    return state.interview.set_speaker(revision, turn_id, int(speaker))


@operation(Open)
def interview_undo(state, tab=None):
    """`tab` is the tab the person is in. If the step to take back was
    made in the other one, nothing changes and the reply says `switch`."""

    return state.interview.undo(tab)


@operation(Open)
def interview_redo(state, tab=None):
    return state.interview.redo(tab)


@operation(Open)
def interview_set_topic(state, revision, turn_id, title=""):
    """A new topic begins at a turn; the title may be empty."""

    return state.interview.set_topic(revision, int(turn_id), str(title or ""))


@operation(Open)
def interview_remove_topic(state, revision, turn_id):
    return state.interview.remove_topic(revision, int(turn_id))


# -- proofreading --------------------------------------------------------------


@operation(Open)
def interview_check(state, guide="", notes=""):
    """Runs the proofreading checks on the transcript as it stands. The
    guide and notes the person has written are saved. The reply names the
    revision that was checked: the window may have moved on while the
    checks ran."""

    study = state.study
    state.interview.save_context(str(guide or ""), str(notes or ""))
    value = state.interview.value
    with study.file() as store:
        vocabularies = store.vocabularies(study.id)
    found = check(value.transcript, study_lexicon(study.language, vocabularies), value.dismissals)
    return {"revision": value.revision, "flags": [shown(flag, value.transcript) for flag in found]}


@operation(*WITH_STUDY)
def known_words(state, words):
    """For each of the words, whether the dictionary of the study's
    language has it. Replacing throughout the text asks: it has to tell
    a name from an ordinary word that is spelled the same."""

    language = state.study.language
    return {"known": {str(word): in_dictionary(str(word), language) for word in list(words or [])[:400]}}


@operation(Open)
def interview_dismiss(state, revision, spans, kind):
    """The person's "no" to what the program said about each of these
    runs of words: a kind of proofreading flag, or "personal_data"."""

    return state.interview.dismiss(revision, _spans(spans), str(kind))


# -- anonymization: every reply carries what the tab shows ---------------------


@operation(Open)
def interview_anonymization(state, fresh=False):
    """What the anonymization tab shows. Searches the text for personal
    data first if it has changed since the last search, or if `fresh`."""

    return state.interview.anonymization(bool(fresh))


@operation(Open)
def interview_accept(state, revision, spans, entity=None, category="", pseudonym=None):
    """These runs of words name an entity: the existing one `entity`,
    or a new one with this category and pseudonym (none: left visible)."""

    return state.interview.accept(
        revision, _spans(spans), None if entity is None else int(entity), str(category or ""), pseudonym
    )


@operation(Open)
def interview_mark(state, revision, span, category):
    return state.interview.mark(revision, (span[0], span[1]), str(category))


@operation(Open)
def interview_remove_mention(state, revision, span):
    return state.interview.remove_mention(revision, (span[0], span[1]))


@operation(Open)
def interview_set_category(state, revision, entity, category):
    return state.interview.set_category(revision, int(entity), str(category))


@operation(Open)
def interview_set_pseudonym(state, revision, entity, pseudonym):
    return state.interview.set_pseudonym(revision, int(entity), pseudonym)


@operation(Open)
def interview_join_entities(state, revision, entity, into):
    return state.interview.join_entities(revision, int(entity), int(into))


@operation(Open)
def interview_name_speaker(state, revision, speaker, name):
    return state.interview.name_speaker(revision, int(speaker), str(name or ""))


# -- what is saved out of the interview ----------------------------------------


def _anonymized(interview: OpenInterview) -> Interview:
    """The interview with nothing left undecided. A text with undecided
    findings must not leave the device: quotes from it spread into reports
    and can never be pulled back."""

    try:
        return interview.anonymized()
    except OpenFindings as left:
        raise Refused(t("project.unresolved", count=left.count)) from None


def _recording_name(interview: OpenInterview) -> str:
    """The name of the interview's recording, or of its file if the
    recording's name is not known."""

    return interview.details().recording or interview.path.name.removesuffix(INTERVIEW_SUFFIX)


def _safe_text_name(suggested_name) -> str:
    safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(str(suggested_name)).name)
    safe_name = safe_name.strip(" .") or "transcript.txt"
    if not safe_name.lower().endswith(".txt"):
        safe_name += ".txt"
    return safe_name


@operation(Open)
def save_anonymized_text(state, *, shell):
    """Saves the anonymized transcript as a text file. Refused while a
    finding is undecided."""

    anonymized = _anonymized(state.interview)
    destination = shell.ask(
        "save",
        save_filename=_safe_text_name(file_names.anonymized_text(_recording_name(state.interview))),
        file_types=(t("api.filetype_text"), t("api.filetype_all")),
    )
    if destination is None:
        return {"cancelled": True}
    destination.write_text(rendering.transcript_text(anonymized, True, state.study.language), encoding="utf-8")
    return {"cancelled": False, "name": destination.name, "path": str(destination)}


@operation(Open)
def save_key_archive(state, password, *, shell):
    """The anonymization key exists only under a password.

    The archive is an ordinary zip: 7-Zip, WinRAR or the program itself
    will open it. The very same encrypted copy goes into the interview
    file, never the key in plain text: interview files are passed from
    hand to hand, and an unprotected key has no place in them. The
    password is stored nowhere: forget it, and the key cannot be opened."""

    if not str(password or ""):
        raise Refused(t("api.key_needs_password"))
    interview = state.interview.value
    inner_name = file_names.key(_recording_name(state.interview))
    destination = shell.ask(
        "save",
        save_filename=inner_name.removesuffix(".txt") + ".zip",
        file_types=(t("api.filetype_zip"), t("api.filetype_all")),
    )
    if destination is None:
        return {"cancelled": True}
    if destination.suffix.lower() != ".zip":
        destination = destination.with_suffix(".zip")
    archive = make_secret_zip(inner_name, str(rendering.key_text(interview)), str(password))
    destination.write_bytes(archive)
    try:
        state.interview.keep_key_archive(archive, len(rendering.key(interview)))
    except Exception:
        log.exception("the key archive was not kept in the interview file")
    return {"cancelled": False, "name": destination.name, "path": str(destination)}


@operation(Open)
def export_interview(state):
    """Puts the finished interview into the study folder as a single file.

    The program only writes the file. It is sent by a separate script
    that the lead put in the same folder: the network is none of the
    program's business."""

    study = state.study
    anonymized = _anonymized(state.interview)
    details = state.interview.details()
    with study.file() as store:
        version = store.version(study.id)
        header = store.load_study() or {}

    recording = details.recording or (state.recording.first if state.recording else "")
    parsed_name = parse_interview_name(recording)
    export = build_export(
        study={
            "title": header.get("title", ""),
            "version": version.get("version", ""),
            "issued_at": version.get("issued_at", ""),
        },
        interview={
            "key": interview_stem(recording),
            "study": parsed_name.study,
            "interviewer": parsed_name.interviewer,
            "number": parsed_name.number,
            "respondent": parsed_name.respondent,
            "duration": details.duration,
            "anonymized_at": time.time(),
        },
        turns=rendering.turns_for_export(anonymized, study.language),
        notes=details.notes,
        coder=researcher_name(),
    )
    destination = study.folder / export_name(export["interview"]["key"])
    destination.write_text(json.dumps(export, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "path": str(destination),
        "name": destination.name,
        "turns": len(export["turns"]),
        "inbox": version.get("inbox", ""),
    }
