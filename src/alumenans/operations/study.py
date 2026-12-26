"""Operations on the study: choosing its folder, unlocking it, and the
list of its interviews."""

import logging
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
from alumenans.operations.study_view import listed
from alumenans.storage.study_store import study_path_for
from alumenans.study.open_study import OpenStudy

LAST_FOLDER = state_file(".last-folder")

NAME_LENGTH = 120

log = logging.getLogger(__name__)


@transition(NoStudy, Locked, Preparing, *AT_REST)
def study_open(state: State, folder: str = "", *, window):
    """Chooses the study folder. If `folder` is empty, the user chooses
    one in a dialog.

    Nothing is read or written yet. The study is then opened with its
    password (`study_unlock`), or created with a new password
    (`study_create`). The session's view says whether the folder already
    holds a study."""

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
    password. `language` is the code of the language that its interviews
    are recorded in. It cannot be changed later."""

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
        _remember_folder(study.folder)
        return Unlocked(study)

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
    """Returns a name that the user typed for a study or an interview,
    with single spaces between its words. Raises Refused if the name is
    empty or too long."""

    name = " ".join(name.split())
    if not name or len(name) > NAME_LENGTH:
        raise Refused(t("api.bad_name", n=NAME_LENGTH))
    return name


def looked(study: OpenStudy) -> dict:
    """Looks at the study's folder and returns the reply that tells the
    frontend the study's title and its list of interviews."""

    return {"study": listed(study.look())}


@operation(*WITH_STUDY)
def study_view(state: Unlocked | Chosen | Transcribing | Open):
    """Returns the study's title and its list of interviews, as they are
    on disk now."""

    return looked(state.study)


@operation(*AT_REST)
def study_rename(state: Unlocked | Chosen | Open, title: str):
    """Changes the title of the study."""

    state.study.rename(named(title))
    return looked(state.study)


@operation(*AT_REST)
def rename_interview(state: Unlocked | Chosen | Open, id: str, name: str):
    """Changes the name of an interview. The names of its files do not
    change."""

    state.study.rename_interview(state.study.look().worked(id), named(name))
    return looked(state.study)


@transition(*AT_REST)
def delete_interview(state: Unlocked | Chosen | Open, id: str, with_recording: bool = False):
    """Deletes an interview: its file, and the files of its recording if
    `with_recording` is true."""

    study = state.study
    entry = study.look().worked(id)
    recording = getattr(state, "recording", None)
    about_it = (isinstance(state, Open) and state.interview.path == entry.file) or (
        recording is not None and not set(recording.paths).isdisjoint(entry.recording)
    )
    # If the interview is open, or its recording is chosen, the session
    # leaves that state first, so that the files are closed before they
    # are deleted.
    after = Unlocked(study) if about_it else state

    def delete() -> Moved:
        try:
            study.delete_interview(entry, with_recording)
            return Moved(after, looked(study))
        except Exception as error:
            # The reply is a refusal, and it still carries the session's view.
            log.exception("an interview was not deleted")
            return Moved(after, refused(t("api.delete_failed", error=error)))

    return Moved(after, then=delete)


def _remember_folder(folder) -> None:
    """Stores the folder of the study that was opened last, so that it
    can be offered at the next launch."""

    try:
        LAST_FOLDER.parent.mkdir(parents=True, exist_ok=True)
        LAST_FOLDER.write_text(str(folder), encoding="utf-8")
    except OSError:
        pass


@operation()
def last_study_folder(state: State):
    """Returns the folder of the study that was opened last, to offer it
    again. The folder is empty in the reply if it no longer holds a study."""

    try:
        path = LAST_FOLDER.read_text(encoding="utf-8").strip()
    except OSError:
        path = ""
    if not path or not study_path_for(path).is_file():
        return {"folder": ""}
    return {"folder": path, "name": Path(path).name}


# -- the vocabulary: words that proofreading does not flag ---------------------


@operation(*WITH_STUDY)
def study_add_word(state: Unlocked | Chosen | Transcribing | Open, word: str):
    added = state.study.add_word(word)
    return {"word": added, "words": _words(state.study)}


@operation(*WITH_STUDY)
def study_words(state: Unlocked | Chosen | Transcribing | Open):
    return {"words": _words(state.study)}


@operation(*WITH_STUDY)
def study_remove_word(state: Unlocked | Chosen | Transcribing | Open, word: str):
    state.study.remove_word(word)
    return {"words": _words(state.study)}


def _words(study: OpenStudy) -> list[str]:
    """Lists the words of the study's vocabulary for the frontend."""

    return [entry.spellings[0] for entry in study.vocabulary().entries]
