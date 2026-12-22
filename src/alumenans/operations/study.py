"""Operations on the study: choosing its folder, unlocking it, and the
list of its interviews."""

import logging
import re
from dataclasses import replace
from pathlib import Path

from alumenans import languages, models
from alumenans.i18n import t
from alumenans.jobs import Ended, Job
from alumenans.operations.view import detectors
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
    Study,
    Transcribing,
    Unlocked,
    operation,
    refused,
    transition,
)
from alumenans.storage import cipher
from alumenans.storage.cipher import StudySecret
from alumenans.storage.interview_store import InterviewStore, summaries
from alumenans.storage.study_store import study_path_for

LAST_FOLDER = state_file(".last-folder")

MEDIA_SUFFIXES = {".mp3", ".wav", ".wma", ".mp4", ".m4a", ".ogg"}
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

    target = study_path_for(state.folder)
    if not target.is_file():
        raise Refused(t("study.no_study_file"))
    secret = StudySecret.for_file(target, password)
    # A trial open: a wrong password must not leave the study half-unlocked.
    cipher.connect(target, secret).close()
    return _prepare(Study.open(state.folder, secret), session)


@transition(Locked)
def study_create(state: Locked, password: str = "", language: str = "", *, session):
    """Starts a new study in the chosen folder, protected by a new
    password. `language` is the code of the language its interviews are
    recorded in; it is not changed afterwards."""

    if study_path_for(state.folder).is_file():
        raise Refused(t("study.already_exists"))
    if len(password) < cipher.MIN_PASSWORD_LENGTH:
        raise Refused(t("study.password_too_short", n=cipher.MIN_PASSWORD_LENGTH))
    languages.get(language)
    return _prepare(Study.open(state.folder, StudySecret.create(password), language), session)


def _downloader(language) -> Job:
    """Makes the job that downloads the models of `language` that are
    missing."""

    return Job(["-m", "alumenans.models", language.code])


def _prepare(study: Study, session: Session) -> Moved:
    """Leads from a study whose password was right to the unlocked study.

    If models of the study's language are missing, the session is
    `Preparing` while a job downloads them. This is the only time that
    the app uses the network, and no interview file is read before it is
    over. If the download fails or the user stops it, the study is locked
    again."""

    wanted = models.of(study.language)
    if not models.missing(wanted):
        try:
            listed(study)
        except BaseException:
            # The session does not hold the study yet, so nothing else
            # would close it.
            study.close()
            raise
        return Moved(Unlocked(study))

    job = _downloader(study.language)
    preparing = Preparing(study, job)

    def after(end: Ended) -> State:
        if end.status == "stopped":
            return Locked(study.folder)
        if end.status == "failed" or models.missing(wanted):
            return Locked(study.folder, (end.error or t("models.failed"))[:400])
        try:
            listed(study)
        except Exception as failure:
            log.exception("the study was not opened")
            return Locked(study.folder, str(failure)[:400] or type(failure).__name__)
        return Unlocked(study)

    def ended(end: Ended) -> None:
        """Runs on the job's thread, when the downloader has exited."""

        session.move(preparing, lambda: after(end))

    return Moved(preparing, then=lambda: job.start(ended))


@operation()
def load_detectors(state: State):
    """Starts loading the detectors of the study's language, in the
    background. The window asks for it when proofreading begins, not
    before: transcription needs the memory."""

    if isinstance(state, WITH_STUDY):
        state.study.loading.start(state.study.language)
    return {"detectors": detectors(state)}


# -- the list of the study's interviews ---------------------------------------


def listed(study: Study) -> None:
    """Looks at the study's folder again: after something the list shows
    has changed."""

    study.listing = study_payload(study)


def _relisted(state: State, reply: dict | None = None) -> Moved:
    """The same state with the list looked at again, so that the window is
    told the list with the reply."""

    listed(state.study)
    return Moved(replace(state), reply)


def _entry(key: str, name: str, **more) -> dict:
    """One line of the list. `project` is the interview file, if there is
    work; `paths` the recording's files, if they are there to be heard."""

    return {
        "key": key,
        "name": name,
        "project": "",
        "paths": [],
        "size": 0,
        # The tab the interview was left on; none before it is transcribed.
        "stage": "",
        # Whether the anonymized text was saved of the interview as it
        # stands, when it was last saved, and what its file calls it.
        "exported": False,
        "exported_at": None,
        "exported_file": None,
        "export_name": "",
        # When the interview's file was deleted, for the line that is left
        # of an interview saved for others.
        "forgotten_at": None,
        **more,
    }


def _in_order(name: str) -> list:
    """What names are sorted by: a number inside a name by its value."""

    # `isdecimal`, as `\d` is: a superscript two is a digit and no number.
    return [int(piece) if piece.isdecimal() else piece.casefold() for piece in re.split(r"(\d+)", name)]


def located(files: list[str]) -> list[Path]:
    """The files of a recording, if all of them are where they should be."""

    return [Path(file).resolve() for file in files] if all(Path(file).is_file() for file in files) else []


def taken_by(study: Study, paths, but: dict | None = None) -> dict | None:
    """The line of an interview that has one of these files as its
    recording, if there is one besides `but`: a file is the sound of one
    interview, or deleting one would take the other's."""

    files = {str(path) for path in paths}
    for entry in study.listing.get("interviews", ()):
        if entry["project"] and entry is not but and not files.isdisjoint(entry["paths"]):
            return entry
    return None


def study_interviews(study: Study, media: list[Path], forgotten: list[dict]) -> tuple[list[dict], list[str]]:
    """The list of the study's interviews, and the interview files that
    could not be read.

    Its basis is the interview files, not the recordings: a recording may
    be deleted once it has been transcribed, and the work on it must not
    vanish from the list with it. Each interview file is a line. A
    recording of the folder that no interview names as its own is a line
    too: an interview not started yet. Both are in the order of their
    names. Last come the lines left of interviews that were saved for
    others and deleted."""

    found, unreadable = summaries(study.folder, study.secret, study.language.code)
    problems = [t("api.unreadable_interview", name=item["name"], error=item["error"]) for item in unreadable]
    entries = []
    claimed = set()
    for summary in found:
        paths = located(summary["recording_files"])
        claimed.update(paths)
        entries.append(
            _entry(
                summary["path"],
                summary["name"],
                project=summary["path"],
                paths=[str(path) for path in paths],
                stage=summary["stage"],
                exported=summary["exported"],
                exported_at=summary["exported_at"],
                exported_file=summary["exported_file"],
                export_name=summary["export_name"],
            )
        )
    for path in media:
        if path not in claimed:
            entries.append(_entry(str(path), path.stem, paths=[str(path)]))
    for entry in entries:
        entry["size"] = sum(Path(path).stat().st_size for path in entry["paths"])
    entries.sort(key=lambda entry: _in_order(entry["name"]))
    entries.extend(
        _entry(f"forgotten:{line['id']}", line["name"], exported_at=line["exported_at"], forgotten_at=line["forgotten_at"])
        for line in forgotten
    )
    return entries, problems


def study_payload(study: Study) -> dict:
    """Everything the window shows about the unlocked study."""

    with study.file() as store:
        title = store.load_study()["title"]
        if not title:
            # A study is called after its folder until the person renames it.
            title = study.folder.name
            store.set_title(study.id, title)
        forgotten = store.forgotten()
    media = sorted(item.resolve() for item in study.folder.iterdir() if item.suffix.lower() in MEDIA_SUFFIXES)
    interviews, problems = study_interviews(study, media, forgotten)
    _remember_folder(study.folder)
    return {
        "folder": str(study.folder),
        "title": title,
        "language": study.language.code,
        "interviews": interviews,
        # Interview files the password doesn't open may be whole
        # interviews, and must not vanish from the list silently.
        "problems": problems,
    }


def entry_of(study: Study, key: str) -> dict:
    """The line of the list with this key."""

    for entry in study.listing.get("interviews", ()):
        if entry["key"] == key:
            return entry
    raise Refused(t("api.work_file_not_found"))


def interview_of(study: Study, recording: Path) -> dict | None:
    """The line of the interview that names this file as the first of its
    recording, if there is one."""

    for entry in study.listing.get("interviews", ()):
        if entry["project"] and entry["paths"] and Path(entry["paths"][0]) == recording:
            return entry
    return None


def named(name: str) -> str:
    """A name the person typed, for a study or an interview."""

    name = " ".join(name.split())
    if not name or len(name) > NAME_LENGTH:
        raise Refused(t("api.bad_name", n=NAME_LENGTH))
    return name


@transition(*AT_REST)
def study_refresh(state: Unlocked | Chosen | Open):
    """Looks at the folder again and tells the window the list: asked when
    the list comes into view."""

    return _relisted(state)


@transition(*AT_REST)
def study_rename(state: Unlocked | Chosen | Open, title: str):
    with state.study.file() as store:
        store.set_title(state.study.id, named(title))
    return _relisted(state)


@transition(*AT_REST)
def rename_interview(state: Unlocked | Chosen | Open, id: str, name: str):
    """Gives an interview of the list another name. Its files keep theirs."""

    entry = entry_of(state.study, id)
    if not entry["project"]:
        raise Refused(t("api.work_file_not_found"))
    store = InterviewStore(entry["project"], state.study.secret)
    try:
        store.set_name(named(name))
    finally:
        store.close()
    return _relisted(state)


@transition(*AT_REST)
def delete_interview(state: Unlocked | Chosen | Open, id: str, with_recording: bool = False):
    """Deletes an interview of the list: its file, and its recording too if
    asked. Really deleted, not moved to a bin. If its anonymized text was
    saved, the study keeps a line about it, under the name of the file it
    was saved as: the name for export may have been changed since. The
    window asks the person first."""

    study = state.study
    # What the list last said of the interview may be older than its last save.
    listed(study)
    entry = entry_of(study, id)
    if not entry["project"]:
        raise Refused(t("api.work_file_not_found"))
    project = Path(entry["project"])
    recording = getattr(state, "recording", None)
    about_it = (isinstance(state, Open) and state.interview.path == project) or (
        recording is not None and not {str(path) for path in recording.paths}.isdisjoint(entry["paths"])
    )
    # What the session holds of the interview is let go of first.
    after = Unlocked(study) if about_it else replace(state)

    def delete() -> Moved | None:
        problem = None
        try:
            for path in entry["paths"] if with_recording else ():
                Path(path).unlink(missing_ok=True)
            # With the files the database keeps beside its own.
            for suffix in ("", "-wal", "-shm"):
                project.with_name(project.name + suffix).unlink(missing_ok=True)
            if entry["exported_at"]:
                with study.file() as store:
                    store.add_forgotten(entry["exported_file"] or entry["export_name"], entry["exported_at"])
            listed(study)
        except Exception as error:
            # Whatever went wrong, the window is told where the session is now.
            log.exception("an interview was not deleted")
            problem = refused(t("api.delete_failed", error=error))
        return Moved(replace(after), problem) if problem else None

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
    with state.study.file() as store:
        added = store.add_word(state.study.id, word)
        return {"word": added, "words": store.words(state.study.id)}


@operation(*WITH_STUDY)
def study_words(state: Unlocked | Chosen | Transcribing | Open):
    with state.study.file() as store:
        return {"words": store.words(state.study.id)}


@operation(*WITH_STUDY)
def study_remove_word(state: Unlocked | Chosen | Transcribing | Open, word: str):
    with state.study.file() as store:
        store.remove_word(state.study.id, word)
        return {"words": store.words(state.study.id)}
