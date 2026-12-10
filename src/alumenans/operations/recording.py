"""Operations on a recording and on what becomes of it: opening an
interview of the study, choosing a recording, and its transcription."""

import logging
from pathlib import Path

from alumenans.i18n import t
from alumenans.interview_name import group_parts, parse_interview_name
from alumenans.operations.interview import created, opened
from alumenans.operations.study import MEDIA_SUFFIXES, listed
from alumenans.session import (
    AT_REST,
    Chosen,
    Moved,
    Open,
    Recording,
    Refused,
    Session,
    State,
    Study,
    Transcribing,
    Unlocked,
    operation,
    transition,
)
from alumenans.storage.interview_store import interview_path_for
from alumenans.transcription.core import validate_media_path, validate_speaker_count

log = logging.getLogger(__name__)


@transition(*AT_REST)
def open_interview(state: Unlocked | Chosen | Open, id: str):
    """Opens one of the study's interviews, by its key in the list: the
    work on it if there is any, with the recording if it is there, and
    otherwise the recording, to be transcribed."""

    entry = next((item for item in state.study.listing.get("recordings", ()) if item["key"] == id), None)
    if entry is None:
        raise Refused(t("api.work_file_not_found"))
    return _enter(state.study, entry["paths"], Path(entry["project"]) if entry["project"] else None)


@transition(*AT_REST)
def choose_recording(state: Unlocked | Chosen | Open, *, shell):
    """Asks for a recording in a dialog, for one that is not in the study's
    folder, and opens it as `open_interview` would."""

    selected = shell.ask(
        "open",
        directory=str(state.study.folder),
        allow_multiple=False,
        file_types=(t("api.filetype_media"), t("api.filetype_all")),
    )
    if selected is None:
        return {"cancelled": True}
    chosen = validate_media_path(selected)
    # The person picks a file, not a recording: they click the first part
    # meaning the whole conversation.
    paths = _siblings(chosen)
    project = interview_path_for(paths[0], state.study.folder)
    moved = _enter(state.study, paths, project if project.is_file() else None)
    if isinstance(moved.state, Open):
        # The interview has its recording now: the list says so.
        listed(state.study)
    return moved


def _enter(study: Study, paths, project: Path | None) -> Moved:
    """To the work in the file `project`, or, without one, to the recording."""

    # The parts of an interrupted interview are all taken at once: it is
    # one conversation, and transcribing it in halves means getting two
    # different "Speaker 1"s and turn numbering starting over.
    recording = Recording.of([validate_media_path(path) for path in paths]) if paths else None
    interview = opened(study, project, recording) if project is not None else None
    if interview is not None:
        return Moved(Open(study, interview, recording), {"cancelled": False})
    if recording is None:
        raise Refused(t("api.work_file_not_found"))
    return Moved(Chosen(study, recording), {"cancelled": False})


def _siblings(path: Path) -> list[Path]:
    """The file with the other parts of the same interview lying alongside,
    in order: that is exactly why the file name contains a number."""

    neighbours = [item for item in sorted(path.parent.glob("*")) if item.suffix.lower() in MEDIA_SUFFIXES]
    key = parse_interview_name(path).key
    for group in group_parts(neighbours):
        if parse_interview_name(group[0]).key == key:
            return [Path(item) for item in group]
    return [path]


@transition(Chosen)
def transcribe(state: Chosen, speakers: int = 2, guide: str = "", notes: str = "", *, shell, session):
    """Starts the transcription of the chosen recording. When it is over,
    the interview is made from it, with this guide and these notes, and is
    the open one."""

    return _transcribe(state, speakers, guide, notes, shell, session)


@transition(Open)
def transcribe_again(state: Open, speakers: int = 2, guide: str = "", notes: str = "", *, shell, session):
    """Transcribes the recording of the open interview anew, say with
    another number of speakers. The work on the interview is thrown away
    when the transcription is over; the window says so first."""

    if state.recording is None:
        raise Refused(t("api.choose_media_first"))
    return _transcribe(state, speakers, guide, notes, shell, session)


def _transcribe(state: Chosen | Open, speakers: int, guide: str, notes: str, shell, session: Session) -> Moved:
    study, recording = state.study, state.recording
    speakers = validate_speaker_count(speakers)
    transcribing = Transcribing(study, recording, guide, notes)

    def finished(status: str, result: dict | None, error: str | None) -> None:
        """On the manager's thread, when the worker is through."""

        def after() -> State:
            if status != "done":
                problem = (error or t("transcription.not_finished")) if status == "error" else ""
                return Chosen(study, recording, problem)
            try:
                interview = created(study, recording, result, guide, notes)
                listed(study)
            except Exception as failure:
                log.exception("the interview was not made from its transcription")
                return Chosen(study, recording, str(failure)[:400] or type(failure).__name__)
            return Open(study, interview, recording)

        session.move(transcribing, after)
        # The transcript is in the interview file now, and nowhere else.
        shell.transcriber.reset()

    def start() -> Moved | None:
        reply = shell.transcriber.start(list(recording.paths), study.language.code, speakers, finished)
        return None if reply.get("ok") else Moved(Chosen(study, recording), reply)

    return Moved(transcribing, then=start)


@operation(Transcribing)
def cancel_transcription(state: Transcribing, *, shell):
    """Asks the transcription to stop. The session leaves `Transcribing`
    when it has."""

    return shell.transcriber.cancel()
