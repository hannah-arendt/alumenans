"""Operations on the study: choosing its folder, unlocking it, and the
list of its interviews."""

import logging
from dataclasses import replace
from pathlib import Path

from alumenans import models
from alumenans.i18n import t
from alumenans.jobs import Ended, Job
from alumenans.paths import state_file
from alumenans.session import (
    AT_REST,
    WITH_STUDY,
    Chosen,
    Locked,
    Moved,
    NoStudy,
    Open,
    Preparing,
    Refused,
    Session,
    State,
    Transcribing,
    Unlocked,
    operation,
    refused,
    transition,
)
from alumenans.storage.study_store import study_path_for
from alumenans.study.open_study import OpenStudy

LAST_FOLDER = state_file(".last-folder")

NAME_LENGTH = 120

log = logging.getLogger(__name__)


@transition(NoStudy, Locked, Preparing, *AT_REST)
def study_open(state: State, folder: str = "", *, window):
    """Chooses the study folder. Without a path, opens the folder picker.

    Nothing is read or written yet: the study opens with its password,
    through study_unlock, or is started with a new one, through
    study_create. The session's view says which of the two the folder needs."""

    if not folder:
        folder = window.ask("folder")
        if folder is None:
            return {"cancelled": True}
    chosen = Path(folder).expanduser()
    if not chosen.is_dir():
        raise Refused(t("api.folder_open_failed"))
    return Moved(Locked(chosen), {"cancelled": False})


@transition(Locked)
def study_unlock(state: Locked, password: str = "", *, session):
    """Opens the chosen study with its password."""

    return _prepare(OpenStudy.unlock(state.folder, password), session)


@transition(Locked)
def study_create(state: Locked, password: str = "", language: str = "", *, session):
    """Starts a new study in the chosen folder, protected by a new
    password. `language` is the code of the language its interviews are
    recorded in; it is not changed afterwards."""

    return _prepare(OpenStudy.create(state.folder, password, language), session)


def _downloader(language) -> Job:
    """Makes the job that downloads the models of `language` that are
    missing."""

    return Job(["-m", "alumenans.models", language.code])


def _prepare(study: OpenStudy, session: Session) -> Moved:
    """Leads from a study whose password was right to the unlocked study.

    If models of the study's language are missing, the session is
    `Preparing` while a job downloads them. This is the only time that
    the app uses the network, and no interview file is read before it is
    over. If the download fails or the user stops it, the study is locked
    again."""

    def unlocked() -> Unlocked:
        contents = study.look()
        _remember_folder(study.folder)
        return Unlocked(study, contents)

    wanted = models.of(study.language)
    if not models.missing(wanted):
        try:
            return Moved(unlocked())
        except BaseException:
            # The session does not hold the study yet, so nothing else
            # would close it.
            study.close()
            raise

    job = _downloader(study.language)
    preparing = Preparing(study, job)

    def after(end: Ended) -> State:
        if end.status == "stopped":
            return Locked(study.folder)
        if end.status == "failed" or models.missing(wanted):
            return Locked(study.folder, (end.error or t("models.failed"))[:400])
        try:
            return unlocked()
        except Exception as failure:
            log.exception("the study was not opened")
            return Locked(study.folder, str(failure)[:400] or type(failure).__name__)

    def ended(end: Ended) -> None:
        """Runs on the job's thread, when the downloader has exited."""

        session.move(preparing, lambda: after(end))

    return Moved(preparing, then=lambda: job.start(ended))


# -- the list of the study's interviews ---------------------------------------


def named(name: str) -> str:
    """A name the person typed, for a study or an interview."""

    name = " ".join(name.split())
    if not name or len(name) > NAME_LENGTH:
        raise Refused(t("api.bad_name", n=NAME_LENGTH))
    return name


def _looked(state: Unlocked | Chosen | Open) -> Moved:
    """Moves to the same state with the study looked at again, so that the
    frontend is told the new list with the reply."""

    return Moved(replace(state, contents=state.study.look()))


@transition(*AT_REST)
def study_refresh(state: Unlocked | Chosen | Open):
    """Looks at the folder again and tells the window the list: asked when
    the list comes into view."""

    return _looked(state)


@transition(*AT_REST)
def study_rename(state: Unlocked | Chosen | Open, title: str):
    state.study.rename(named(title))
    return _looked(state)


@transition(*AT_REST)
def rename_interview(state: Unlocked | Chosen | Open, id: str, name: str):
    """Gives an interview of the list another name. Its files keep theirs."""

    state.study.rename_interview(state.contents.worked(id), named(name))
    return _looked(state)


@transition(*AT_REST)
def delete_interview(state: Unlocked | Chosen | Open, id: str, with_recording: bool = False):
    """Deletes an interview of the list: its file, and its recording too if
    asked. The window asks the person first."""

    study = state.study
    # What the list last said of the interview may be older than its last save.
    contents = study.look()
    entry = contents.worked(id)
    recording = getattr(state, "recording", None)
    about_it = (isinstance(state, Open) and state.interview.path == entry.file) or (
        recording is not None and not set(recording.paths).isdisjoint(entry.recording)
    )
    # What the session holds of the interview is let go of first.
    after = Unlocked(study, contents) if about_it else replace(state, contents=contents)

    def delete() -> Moved:
        problem = None
        try:
            study.delete_interview(entry, with_recording)
            now = study.look()
        except Exception as error:
            # Whatever went wrong, the window is told where the session is now.
            log.exception("an interview was not deleted")
            problem = refused(t("api.delete_failed", error=error))
            now = contents
        return Moved(replace(after, contents=now), problem)

    return Moved(after, then=delete)


def _remember_folder(folder) -> None:
    """The study folder is chosen once, not on every launch."""

    try:
        LAST_FOLDER.parent.mkdir(parents=True, exist_ok=True)
        LAST_FOLDER.write_text(str(folder), encoding="utf-8")
    except OSError:
        pass


@operation()
def last_study_folder(state: State):
    """The study opened last time, offered again at the next launch.

    Only a folder that still holds a study: an empty or vanished one is
    nothing to reopen."""

    try:
        path = LAST_FOLDER.read_text(encoding="utf-8").strip()
    except OSError:
        path = ""
    if not path or not study_path_for(path).is_file():
        return {"folder": ""}
    return {"folder": path, "name": Path(path).name}


# -- the words the study remembers: they silence a proofreading flag, and
# have nothing to do with anonymization ---------------------------------------


@operation(*WITH_STUDY)
def study_add_word(state: Unlocked | Chosen | Transcribing | Open, word: str):
    added = state.study.add_word(word)
    return {"word": added, "words": state.study.vocabulary()}


@operation(*WITH_STUDY)
def study_words(state: Unlocked | Chosen | Transcribing | Open):
    return {"words": state.study.vocabulary()}


@operation(*WITH_STUDY)
def study_remove_word(state: Unlocked | Chosen | Transcribing | Open, word: str):
    state.study.remove_word(word)
    return {"words": state.study.vocabulary()}
