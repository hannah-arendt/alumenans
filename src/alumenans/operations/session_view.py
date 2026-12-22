"""The session as the frontend is told it: the state by name and the
chosen recording."""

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
    """Describes the session for the frontend: the state by name, and
    what the state holds apart from the study's list and the interview.
    The frontend asks for those two itself (`study_view`,
    `interview_view`)."""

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
        # The first file: what the list calls a recording without work by.
        "key": str(recording.first),
        "size": sum(path.stat().st_size for path in recording.paths if path.is_file()),
        "duration": sum(part["duration"] for part in parts),
        "audio_token": recording.token,
        "parts": parts,
    }
