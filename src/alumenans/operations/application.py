"""Operations about the program itself: its interface language, and how far
the job that is running has come."""

from alumenans import i18n
from alumenans.session import State, operation


@operation()
def get_ui_language(state: State):
    """The interface language, and the choices, for the language switch."""

    return {"language": i18n.get_language(), "languages": list(i18n.LANGUAGES)}


@operation()
def set_ui_language(state: State, code: str):
    """Switches the interface language and remembers it.

    Only the interface: the recording language, the models and the
    pseudonyms written into transcripts do not depend on it."""

    return {"language": i18n.set_language(code)}


@operation()
def progress(state: State, heard: int = -1, *, session):
    """Reports what changes without the frontend asking: the running job
    (a download or a transcription).

    `job` is the job's snapshot (see `Job.progress`), or None if no job
    is running. `heard` is the version of the session's view that the
    frontend has. If the session has moved since, as it does when a job
    ends, the reply carries the view again."""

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
