"""Operations on a recording and on what becomes of it: opening an
interview of the study, choosing a recording, and its transcription."""

import logging
from dataclasses import replace
from pathlib import Path, PureWindowsPath

from alumenans import media
from alumenans.i18n import t
from alumenans.jobs import Ended, Job
from alumenans.operations.study import named
from alumenans.session import (
    AT_REST,
    Chosen,
    Moved,
    Open,
    Refused,
    refused,
    Session,
    State,
    Transcribing,
    Unlocked,
    transition,
)
from alumenans.study.open_study import OpenStudy
from alumenans.study.recording import Recording
from alumenans.study.study import Forgotten, Study, Unstarted, Worked, located
from alumenans.transcription.core import validate_speaker_count

log = logging.getLogger(__name__)


@transition(*AT_REST)
def open_interview(state: Unlocked | Chosen | Open, id: str):
    """Opens one of the study's interviews, by its key in the list: the
    work on it if there is any, with the recording if it is there, and
    otherwise the recording, to be transcribed."""

    entry = state.contents.entry(id)
    if isinstance(entry, Forgotten):
        raise Refused(t("api.work_file_not_found"))
    if isinstance(entry, Unstarted):
        return _enter(state, (entry.file,), None)
    return _enter(state, entry.recording, entry)


@transition(*AT_REST)
def choose_recording(state: Unlocked | Chosen | Open, *, window):
    """Asks for a recording in a dialog, for one that is not in the study's
    folder. If an interview of the study names the file as part of its
    recording, that interview opens."""

    chosen = _asked_for_media(state.study, window)
    if chosen is None:
        return {"cancelled": True}
    owner = state.contents.owner([chosen])
    if owner is not None:
        return _enter(state, owner.recording, owner)
    return _enter(state, (chosen,), None)


@transition(Chosen)
def add_part(state: Chosen, *, window):
    """Asks for one more file of the chosen recording: an interview that
    was interrupted lies in several, and is transcribed as one conversation,
    so that "Speaker 1" is one person throughout."""

    chosen = _asked_for_media(state.study, window)
    if chosen is None or chosen in state.recording.paths:
        return {"cancelled": True}
    _free(state.contents, [chosen])
    recording = Recording.of([*state.recording.paths, chosen])
    return Moved(Chosen(state.study, state.contents, recording), {"cancelled": False})


@transition(*AT_REST)
def find_recording(state: Unlocked | Chosen | Open, id: str, *, window):
    """Asks where the recording of an interview of the list is now, for one
    that was moved or renamed, and gives it to the interview. Of a
    recording in several files the person points at one, and the others
    are looked for beside it under the names the interview remembers.

    Nothing ties an interview to its sound but the person's word. A
    recording that is not as long as the one that was transcribed is not
    given at once: the reply names the files and both lengths, for the
    window to ask, and `attach_recording` gives them."""

    entry = state.contents.worked(id)
    chosen = _asked_for_media(state.study, window)
    if chosen is None:
        return {"cancelled": True}
    # The other parts, under the names they had, beside the one pointed at.
    paths = located(chosen.parent / PureWindowsPath(file).name for file in entry.remembered)
    if chosen not in paths:
        paths = (chosen,)
    was = entry.duration
    now = sum(media.duration(path) or 0.0 for path in paths)
    if was and now and abs(was - now) > LENGTH_TOLERANCE:
        return {"cancelled": False, "files": [str(path) for path in paths], "was": was, "now": now}
    return _attached(state, entry, paths)


@transition(*AT_REST)
def attach_recording(state: Unlocked | Chosen | Open, id: str, files: list[str]):
    """Gives an interview of the list these files as its recording: what
    `find_recording` found, after the person agreed to the difference."""

    paths = tuple(media.validate(file).resolve() for file in files)
    return _attached(state, state.contents.worked(id), paths)


# How far, in seconds, two readings of one recording's length may lie apart.
LENGTH_TOLERANCE = 1.0


def _free(contents: Study, paths, but: Worked | None = None) -> None:
    """Refuses files that are the recording of an interview besides `but`."""

    other = contents.owner(paths, but)
    if other is not None:
        raise Refused(t("api.recording_taken", name=other.name))


def _attached(state: Unlocked | Chosen | Open, entry: Worked, paths: tuple[Path, ...]) -> Moved:
    study, contents = state.study, state.contents
    _free(contents, paths, entry)
    # What the session holds of the interview is let go of: it opens again
    # with its sound, and a chosen recording that is now its own is no
    # longer one without work.
    recording = getattr(state, "recording", None)
    about_it = (isinstance(state, Open) and state.interview.path == entry.file) or (
        recording is not None and not set(recording.paths).isdisjoint(paths)
    )
    after = Unlocked(study, contents) if about_it else state

    def attach() -> Moved:
        problem = None
        now = contents
        try:
            study.attach_recording(entry, paths)
            now = study.look()
        except Exception as error:
            log.exception("an interview was not given its recording")
            problem = refused(str(error)[:400] or type(error).__name__)
        return Moved(replace(after, contents=now), problem or {"cancelled": False})

    return Moved(after, then=attach)


def _asked_for_media(study: OpenStudy, window) -> Path | None:
    selected = window.ask(
        "open",
        directory=str(study.folder),
        allow_multiple=False,
        file_types=(t("api.filetype_media"), t("api.filetype_all")),
    )
    return None if selected is None else media.validate(selected).resolve()


def _enter(state: Unlocked | Chosen | Open, paths, entry: Worked | None) -> Moved:
    """Moves to the work on the interview `entry`, with the recording in
    the files `paths`. Without an interview, moves to the recording,
    which is then chosen for transcription."""

    study, contents = state.study, state.contents
    recording = Recording.of([media.validate(path) for path in paths]) if paths else None
    interview = study.open_interview(entry, recording) if entry is not None else None
    if interview is not None:
        return Moved(Open(study, contents, interview, recording), {"cancelled": False})
    if recording is None:
        raise Refused(t("api.work_file_not_found"))
    return Moved(Chosen(study, contents, recording), {"cancelled": False})


@transition(Chosen)
def transcribe(state: Chosen, speakers: int = 2, name: str = "", *, session):
    """Starts the transcription of the chosen recording. When it is over,
    the interview is made from it, under this name, and is the open one.
    Not of a recording an interview has: that would replace the work on it,
    which `transcribe_again` does, and the window asks first."""

    if state.contents.started_from(state.recording.first) is not None:
        raise Refused(t("api.recording_has_work"))
    return _transcribe(
        state, state.recording, speakers, name and named(name), lambda problem: replace(state, problem=problem), session
    )


@transition(*AT_REST)
def transcribe_again(state: Unlocked | Chosen | Open, id: str, speakers: int = 2, *, session):
    """Transcribes the recording of an interview of the list anew, say with
    another number of speakers. The work on the interview is thrown away
    when the transcription is over; the window says so first. If it is
    stopped or fails, the work stays, and nothing is chosen: the recording
    is not one to be transcribed by the way."""

    entry = state.contents.entry(id)
    if not isinstance(entry, Worked) or not entry.recording:
        raise Refused(t("api.choose_media_first"))
    recording = Recording.of([media.validate(path) for path in entry.recording])
    study, contents = state.study, state.contents
    return _transcribe(state, recording, speakers, "", lambda problem: Unlocked(study, contents, problem), session)


def _transcriber(paths: list[Path], language: str, speakers: int) -> Job:
    """Makes the job that transcribes the recording in the files `paths`.
    `language` is the code of the recording's language."""

    return Job(
        [
            "-m",
            "alumenans.transcription.worker",
            "--language",
            language,
            "transcribe",
            *[str(path) for path in paths],
            # No --output: the transcript comes back in the "result"
            # message, so it is never on disk unencrypted.
            "--speakers",
            str(speakers),
        ]
    )


def _transcribe(
    state: Unlocked | Chosen | Open, recording: Recording, speakers: int, name: str, back, session: Session
) -> Moved:
    """Starts the transcription of `recording`. `back` makes the state
    that the session returns to if no interview comes of it. Its argument
    is the reason, which is empty if the user stopped the transcription."""

    study, contents = state.study, state.contents
    speakers = validate_speaker_count(speakers)
    job = _transcriber(list(recording.paths), study.language.code, speakers)
    transcribing = Transcribing(study, contents, recording, job, name)

    def after(end: Ended) -> State:
        if end.status == "stopped":
            return back("")
        if end.status == "failed":
            return back(end.error or t("transcription.not_finished"))
        transcript = (end.result or {}).get("transcript")
        if not isinstance(transcript, dict):
            return back(t("transcription.no_result"))
        try:
            # An interview that already has this recording is replaced.
            had = contents.started_from(recording.first)
            interview = study.create_interview(recording, transcript, name, had)
        except Exception as failure:
            log.exception("the interview was not made from its transcription")
            return back(str(failure)[:400] or type(failure).__name__)
        now = contents
        try:
            now = study.look()
        except Exception:
            # The interview is made and is opened; the list is looked at
            # again when it comes into view.
            log.exception("the study was not listed after a transcription")
        return Open(study, now, interview, recording)

    def ended(end: Ended) -> None:
        """Runs on the job's thread, when the transcriber has exited."""

        session.move(transcribing, lambda: after(end))

    return Moved(transcribing, then=lambda: job.start(ended))
