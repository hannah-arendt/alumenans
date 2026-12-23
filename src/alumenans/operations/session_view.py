"""Builds the frontend's dictionary about the session: the name of the state,
and the chosen recording."""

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
    """Describes the session for the frontend: the name of the state, and
    the fields of the state that are shown, such as the folder and the
    recording. The study's list and the interview are not included. They
    have operations of their own (`study_view`, `interview_view`)."""

    # The version is read before the state. If the state changes in
    # between, the view is newer than its version says, and the frontend
    # simply asks again. The other order could leave it with an old view.
    shown = {"version": session.version}
    state = session.state
    shown["state"] = NAMES[type(state)]
    if isinstance(state, Locked):
        shown["folder"] = str(state.folder)
        # Whether the folder already holds a study, and the languages that
        # a new study can be recorded in.
        shown["exists"] = study_path_for(state.folder).is_file()
        shown["languages"] = languages.codes()
        shown["problem"] = state.problem
    if isinstance(state, Preparing):
        shown["folder"] = str(state.study.folder)
    if isinstance(state, WITH_STUDY):
        shown["folder"] = str(state.study.folder)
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


def _described(recording: Recording) -> dict:
    # One entry per file, with the time at which that file starts within
    # the whole recording: the player uses it to know which file to seek in.
    parts = []
    start = 0.0
    for index, (path, duration) in enumerate(zip(recording.paths, recording.durations)):
        parts.append({"index": index, "name": path.name, "start": round(start, 3), "duration": round(duration, 3)})
        start += duration
    return {
        # The first file. It is the key of the recording's entry in the
        # study's list, if the recording has no interview yet.
        "key": str(recording.first),
        "size": sum(path.stat().st_size for path in recording.paths if path.is_file()),
        "duration": sum(part["duration"] for part in parts),
        "audio_token": recording.token,
        "parts": parts,
    }
