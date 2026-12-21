"""What the window is told without asking for anything in particular: the
session, and how far the things that take long have come."""

from alumenans import languages
from alumenans.session import (
    WITH_STUDY,
    Chosen,
    Locked,
    NoStudy,
    Open,
    Preparing,
    Recording,
    Session,
    State,
    Transcribing,
    Unlocked,
    operation,
)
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
        shown["study"] = state.study.listing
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
    return {
        # The first file: what the list calls a recording without work by.
        "key": str(recording.first),
        "size": sum(path.stat().st_size for path in recording.paths if path.is_file()),
        "duration": sum(part["duration"] for part in recording.parts),
        "audio_token": recording.token,
        "parts": list(recording.parts),
    }


def detectors(state: State) -> dict:
    """How far the loading of the detectors of the study's language is."""

    loading = state.study.loading if isinstance(state, WITH_STUDY) else None
    return {"stage": loading.stage if loading else "idle", "error": loading.error if loading else None}


@operation()
def progress(state: State, heard: int = -1, *, session):
    """Reports what changes without the frontend asking: the running job
    (a download or a transcription) and the loading of the detectors.

    `job` is the job's snapshot (see `Job.progress`), or None if no job
    is running. `heard` is the version of the session's view that the
    frontend has. If the session has moved since, as it does when a job
    ends, the reply carries the view again."""

    job = getattr(state, "job", None)
    reply = {
        "job": job.progress() if job else None,
        "detectors": detectors(state),
    }
    if session.version != heard:
        reply["session"] = session.view()
    return reply


@operation()
def stop_job(state: State):
    """Stops the running job: the download or the transcription. The
    session leaves the state when the job's process has exited. Does
    nothing if no job is running, as when the job ended a moment ago."""

    job = getattr(state, "job", None)
    if job:
        job.close()
    return {}
