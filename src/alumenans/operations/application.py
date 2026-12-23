"""Operations about the app itself: its interface language, and the progress
of the running job."""

from alumenans import i18n
from alumenans.session import State, operation


@operation()
def get_ui_language(state: State):
    """Returns the interface language, and the languages that it can be
    switched to."""

    return {"language": i18n.get_language(), "languages": list(i18n.LANGUAGES)}


@operation()
def set_ui_language(state: State, code: str):
    """Switches the interface language, and stores the choice.

    This changes only the interface. The language of the recordings, the
    models and the pseudonyms do not depend on it."""

    return {"language": i18n.set_language(code)}


@operation()
def progress(state: State, heard: int = -1, *, session):
    """Reports the progress of the running job (a download or a
    transcription).

    In the reply, `job` is the job's snapshot (see `Job.progress`), or
    None if no job is running. `heard` is the version of the session's
    view that the frontend has. If the session has moved since then, as
    it does when a job ends, the reply carries the current view."""

    job = getattr(state, "job", None)
    reply = {"job": job.progress() if job else None}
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
