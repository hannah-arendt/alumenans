"""The session as the frontend is told it: the state by name, the study's
list, and the chosen recording."""

from pathlib import Path

from alumenans import languages
from alumenans.session import (
    WITH_STUDY,
    Chosen,
    Locked,
    NoStudy,
    Open,
    Preparing,
    Session,
    Transcribing,
    Unlocked,
)
from alumenans.study.recording import Recording
from alumenans.study.study import Forgotten, Study, Unstarted, Worked
from alumenans.storage.study_store import study_path_for

NAMES = {
    NoStudy: "none",
    Locked: "locked",
    Preparing: "preparing",
    Unlocked: "unlocked",
    Chosen: "chosen",
    Transcribing: "transcribing",
    Open: "open",
}


def view(session: Session) -> dict:
    """The session as the window draws it: the state by name, and of what
    the state holds, what is shown outside the interview. The interview
    itself the window asks for (`interview_view`) when it sees one open."""

    # The number first: a view older than its number would never be sent again.
    shown = {"version": session.version}
    state = session.state
    shown["state"] = NAMES[type(state)]
    if isinstance(state, Locked):
        shown["folder"] = str(state.folder)
        # Whether the folder holds a study to unlock, or one is to be started,
        # and what a new study may be recorded in.
        shown["exists"] = study_path_for(state.folder).is_file()
        shown["languages"] = languages.codes()
        shown["problem"] = state.problem
    if isinstance(state, Preparing):
        shown["folder"] = str(state.study.folder)
    if isinstance(state, WITH_STUDY):
        shown["folder"] = str(state.study.folder)
        shown["study"] = _listed(state.contents)
    recording = getattr(state, "recording", None)
    if recording is not None:
        shown["recording"] = _described(recording)
    if isinstance(state, (Unlocked, Chosen)):
        shown["problem"] = state.problem
    if isinstance(state, Transcribing):
        shown["name"] = state.name
    if isinstance(state, Open):
        shown["interview"] = str(state.interview.path)
    return shown


def _listed(study: Study) -> dict:
    """Describes a study for the study tab: its title, and one line for
    each entry of its list."""

    return {
        "folder": str(study.folder),
        "title": study.title,
        "language": study.language.code,
        "interviews": [_line(entry) for entry in study.entries],
        "problems": list(study.unreadable),
    }


def _line(entry: Worked | Unstarted | Forgotten) -> dict:
    line = {
        "key": entry.key,
        "name": entry.name,
        # The interview file, if the interview has one.
        "project": "",
        # The files of the recording, if they are there to be heard.
        "paths": [],
        "size": 0,
        # The tab that the interview was left on. Empty before it is transcribed.
        "stage": "",
        # Whether the anonymized text was saved of the interview as it
        # stands, when it was last saved, and what its file is called.
        "exported": False,
        "exported_at": None,
        "exported_file": None,
        "export_name": "",
        # When the interview's file was deleted, for the line that is left
        # of an interview that was saved for others.
        "forgotten_at": None,
    }
    if isinstance(entry, Worked):
        line.update(
            project=str(entry.file),
            paths=[str(path) for path in entry.recording],
            stage=entry.stage,
            exported=entry.export.current,
            exported_at=entry.export.at,
            exported_file=entry.export.file,
            export_name=entry.export.name,
        )
    elif isinstance(entry, Unstarted):
        line.update(paths=[str(entry.file)])
    else:
        line.update(exported_at=entry.exported_at, forgotten_at=entry.forgotten_at)
    line["size"] = sum(Path(path).stat().st_size for path in line["paths"] if Path(path).is_file())
    return line


def _described(recording: Recording) -> dict:
    # One entry per file, with the time at which that file starts within
    # the whole recording: the player uses it to know which file to seek in.
    parts = []
    start = 0.0
    for index, (path, duration) in enumerate(zip(recording.paths, recording.durations)):
        parts.append({"index": index, "name": path.name, "start": round(start, 3), "duration": round(duration, 3)})
        start += duration
    return {
        # The first file: what the list calls a recording without work by.
        "key": str(recording.first),
        "size": sum(path.stat().st_size for path in recording.paths if path.is_file()),
        "duration": sum(part["duration"] for part in parts),
        "audio_token": recording.token,
        "parts": parts,
    }
