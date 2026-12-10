"""Operations on the study: choosing its folder, unlocking it, and what
its interviews share."""

import logging
import re
import threading
from pathlib import Path

from alumenans import languages, models
from alumenans.i18n import t
from alumenans.interview_name import group_parts, parse_interview_name, study_title_from
from alumenans.operations.view import detectors
from alumenans.paths import state_file
from alumenans.session import (
    AT_REST,
    WITH_STUDY,
    Chosen,
    Download,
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
    transition,
)
from alumenans.storage import cipher
from alumenans.storage.cipher import StudySecret
from alumenans.storage.exchange import STUDY_FILE_NAME, read_study_file
from alumenans.storage.interview_store import summaries
from alumenans.storage.study_store import study_path_for

LAST_FOLDER = state_file(".last-folder")

MEDIA_SUFFIXES = {".mp3", ".wav", ".wma", ".mp4", ".m4a", ".ogg"}

log = logging.getLogger(__name__)


@transition(NoStudy, Locked, Preparing, *AT_REST)
def study_open(state: State, folder: str = "", *, shell):
    """Chooses the study folder. Without a path, opens the folder picker.

    Nothing is read or written yet: the study opens with its password,
    through study_unlock, or is started with a new one, through
    study_create. The session's view says which of the two the folder needs."""

    if not folder:
        folder = shell.ask("folder")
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


def _prepare(study: Study, session: Session) -> Moved:
    """The way from a study whose password was right to the unlocked one:
    through the download of the models of its language, if they are
    missing, on a thread. It is the only time after the launch that the
    program reaches the network, and no interview file is read before it
    is over. A study whose models did not come is locked again."""

    preparing = Preparing(study, Download())

    def download() -> None:
        try:
            problem = models.prepare(study.language, preparing.download.said)
            if not problem:
                listed(study)
        except Exception as failure:
            log.exception("the study was not opened")
            problem = str(failure)[:400] or type(failure).__name__
        session.move(preparing, lambda: Locked(study.folder, problem) if problem else Unlocked(study))

    return Moved(preparing, then=threading.Thread(target=download, daemon=True, name="models").start)


@operation()
def load_detectors(state: State):
    """Starts loading the detectors of the study's language, in the
    background. The window asks for it when proofreading begins, not
    before: transcription needs the memory."""

    if isinstance(state, WITH_STUDY):
        state.study.loading.start(state.study.language)
    return {"detectors": detectors(state)}


def listed(study: Study) -> None:
    """Looks at the study's folder again: after an interview was made."""

    study.listing = study_payload(study)


def study_interviews(study: Study, found) -> tuple[list[dict], list[str]]:
    """The list of the series' interviews, first the work, then the
    recordings; and the interview files that could not be read.

    The list used to be built from the folder's contents, and that was a
    mistake. A recording is a consumable: it is deleted once the interview
    has been processed, and the interview would vanish from the first
    screen along with the audio file, even though all the work on it lay
    intact on disk. So the basis of the list is the project files, and the
    recordings found only supplement it with the interviews that have not
    been started yet."""

    entries = {}
    order = []

    def slot(key):
        if key not in entries:
            entries[key] = {
                "key": key,
                "paths": [],
                "name": "",
                "label": "",
                "interviewer": "",
                "number": "",
                "respondent": "",
                "parts": 0,
                "audio": False,
                "project": "",
                "turns": 0,
                "edited": 0,
                "anonymized": 0,
                "duration": 0.0,
            }
            order.append(key)
        return entries[key]

    def describe(item, source):
        parsed = parse_interview_name(source)
        item["name"] = item["name"] or Path(str(source)).name
        item["label"] = item["label"] or parsed.label
        item["interviewer"] = item["interviewer"] or parsed.interviewer
        item["number"] = item["number"] or parsed.number
        item["respondent"] = item["respondent"] or parsed.respondent

    found_interviews, unreadable = summaries(study.folder, study.secret, study.language.code)
    problems = [t("api.unreadable_interview", name=item["name"], error=item["error"]) for item in unreadable]
    for summary in found_interviews:
        source = summary["recording"] or Path(summary["path"]).stem
        item = slot(parse_interview_name(source).key)
        describe(item, source)
        item["project"] = summary["path"]
        item["turns"] = summary["turns"]
        item["edited"] = summary["edited"]
        item["anonymized"] = summary["key_entries"]
        item["duration"] = summary["duration"]
        # A recording outside the study's folder, where it was last: taken
        # if all of it is still there, and the folder has none of its own.
        if summary["recording_files"] and all(Path(file).is_file() for file in summary["recording_files"]):
            item["paths"] = summary["recording_files"]
            item["parts"] = len(item["paths"])
            item["audio"] = True

    for group in group_parts(found):
        item = slot(parse_interview_name(group[0]).key)
        describe(item, group[0])
        item["paths"] = [str(path) for path in group]
        item["parts"] = len(group)
        item["audio"] = True

    def rank(key):
        item = entries[key]
        digits = re.sub(r"\D", "", item["number"])
        return (0, int(digits)) if digits else (1, 0)

    return [entries[key] for key in sorted(order, key=lambda key: (rank(key), entries[key]["label"]))], problems


def study_payload(study: Study) -> dict:
    """Everything the window shows about the unlocked study."""

    with study.file() as store:
        state = store.load_study() or {}
        found = sorted(item for item in study.folder.iterdir() if item.suffix.lower() in MEDIA_SUFFIXES)
        recordings, problems = study_interviews(study, found)
        # The file name already contains the series designation: there is
        # no point asking for it separately.
        if not state.get("title"):
            guessed = study_title_from([item["name"] for item in recordings if item["name"]])
            if guessed:
                store.save_study(study.id, title=guessed)
                state["title"] = guessed
        # The file put together by the lead is read automatically: the
        # person has no reason to remember that it needs "updating".
        if (study.folder / STUDY_FILE_NAME).is_file():
            _import_study_file(study, store, state)
        _remember_folder(study.folder)
        return {
            "folder": str(study.folder),
            "path": str(store.path),
            "recordings": recordings,
            # Gaps in the numbering are not an error: a sociologist's
            # device holds only their own interviews. Interview files
            # the password doesn't open are: they may be whole
            # interviews, and must not vanish from the list silently.
            "problems": problems,
            "title": state.get("title", ""),
            "guide": state.get("guide", ""),
            "programme": state.get("programme", ""),
            "documents": store.documents(study.id),
            "version": store.version(study.id),
            "words": store.words(study.id),
            # The team buttons are needed only by those working from
            # the lead's file. A solo transcription does without them.
            "team": bool(store.version(study.id).get("version")),
        }


def _import_study_file(study: Study, store, state) -> None:
    """Reads the file put together by the lead and puts everything in its place."""

    data = read_study_file(study.folder / STUDY_FILE_NAME)
    store.save_study(study.id, title=data["title"], guide=data["guide"], programme=data["programme"])
    store.save_version(
        study.id,
        version=data["version"],
        issued_at=data["issued_at"],
        issued_by=data["issued_by"],
        inbox=data["inbox"],
    )
    for word in data["words"]:
        store.add_word(study.id, word, source="study")
    for document in data["documents"]:
        if document["text"]:
            store.save_document(
                study.id, filename=document["name"], text=document["text"], kind=document["kind"]
            )
    state.update(
        {
            "title": data["title"],
            "guide": data["guide"] or state.get("guide", ""),
            "programme": data["programme"] or state.get("programme", ""),
        }
    )


def _remember_folder(folder) -> None:
    """The study folder is chosen once, not on every launch."""

    try:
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


@operation(*WITH_STUDY)
def study_documents(state: Unlocked | Chosen | Transcribing | Open, interview: str | None = None):
    with state.study.file() as store:
        return {"documents": store.documents(state.study.id, interview)}


@operation(*WITH_STUDY)
def study_save_documents(state: Unlocked | Chosen | Transcribing | Open, title: str = "", guide: str = "", programme: str = ""):
    """The guide and the programme belong to the study, not to an individual recording."""

    with state.study.file() as store:
        store.save_study(
            state.study.id, title=title, guide=guide, programme=programme
        )
        return {"path": str(store.path)}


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
