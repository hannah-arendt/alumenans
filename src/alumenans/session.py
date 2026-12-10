"""The session: where the person is in the program, as one value.

A session is in exactly one state, and a state holds exactly what exists
in it: there is no study without a folder, and no open interview without
an unlocked study. An operation is a function that names the states it
can run in; `Session.call` is the only code that reads the current state
or replaces it, and it turns whatever an operation raises into the reply.
"""

from __future__ import annotations

import inspect
import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from alumenans import languages
from alumenans.detection.detectors import Loading
from alumenans.document.editing import EditError
from alumenans.i18n import t
from alumenans.languages import Language
from alumenans.open_interview import OpenInterview, StaleRevision
from alumenans.storage import cipher
from alumenans.storage.cipher import StudySecret
from alumenans.storage.exchange import ExchangeError
from alumenans.storage.study_store import StudyError, StudyStore, study_path_for
from alumenans.transcription.core import TranscriptionError, probe_media_duration

log = logging.getLogger(__name__)


# -- what the states hold ------------------------------------------------------


class Study:
    """An unlocked study: its folder, the secret every file of it opens
    with, its file, the language of its recordings, and the detectors of
    that language, loaded ahead of the search."""

    def __init__(self, folder: Path, secret: StudySecret, store: StudyStore, language: Language) -> None:
        self.folder = folder
        self.secret = secret
        self.language = language
        self.id = store.ensure_study()
        self.loading = Loading()
        self._store = store
        # The window calls from a new thread each time, and the file is one
        # connection. Re-entrant: an ordinary lock would deadlock on a nested use.
        self._lock = threading.RLock()

    @classmethod
    def open(cls, folder: Path, secret: StudySecret, language: str | None = None) -> Study:
        """The study in the folder. With `language`, the code of the language
        its interviews are recorded in, the study file is started."""

        store = StudyStore(study_path_for(folder), secret)
        try:
            store.ensure_study(language)
            code = store.load_study()["language"]
            try:
                found = languages.get(code)
            except languages.UnknownLanguage:
                raise StudyError(t("study.unknown_language", code=code)) from None
            return cls(folder, secret, store, found)
        except BaseException:
            store.close()
            raise

    @contextmanager
    def file(self) -> Iterator[StudyStore]:
        """The study file, for one caller at a time."""

        with self._lock:
            yield self._store

    def close(self) -> None:
        with self._lock:
            try:
                self._store.close()
            except Exception:
                pass


@dataclass(frozen=True)
class Recording:
    """The files of one conversation. An interrupted interview lies on disk
    as several files: each is served to the player separately, while
    proofreading knows them as one continuous sound."""

    paths: tuple[Path, ...]
    # Goes into the address the player asks for, so that it does not keep
    # the sound of the recording chosen before.
    token: str

    @classmethod
    def of(cls, paths) -> Recording:
        return cls(tuple(Path(path) for path in paths), f"{time.time_ns():x}")

    @property
    def first(self) -> Path:
        return self.paths[0]

    def parts(self) -> list[dict]:
        """The files with their start in the time of the whole interview."""

        parts = []
        start = 0.0
        for index, path in enumerate(self.paths):
            length = probe_media_duration(path) or 0.0
            parts.append(
                {"index": index, "name": path.name, "start": round(start, 3), "duration": round(length, 3)}
            )
            start += length
        return parts


class Download:
    """What the download of a language's models last said."""

    def __init__(self) -> None:
        self.message = ""

    def said(self, message: str) -> None:
        self.message = message


# -- the states ----------------------------------------------------------------


@dataclass(frozen=True)
class NoStudy:
    """No folder is chosen."""


@dataclass(frozen=True)
class Locked:
    """A folder is chosen. Nothing in it is read until its password is given."""

    folder: Path


@dataclass(frozen=True)
class Preparing:
    """The password was right, and the models of the study's language are
    being downloaded. No interview file is read before that is over."""

    study: Study
    download: Download


@dataclass(frozen=True)
class Unlocked:
    """The study is open and nothing in it is chosen."""

    study: Study


@dataclass(frozen=True)
class Chosen:
    """A recording is chosen, and no work on it is open."""

    study: Study
    recording: Recording


@dataclass(frozen=True)
class Open:
    """An interview is being worked on, with its recording if it is there."""

    study: Study
    interview: OpenInterview
    recording: Recording | None


State = NoStudy | Locked | Preparing | Unlocked | Chosen | Open
ANY = (NoStudy, Locked, Preparing, Unlocked, Chosen, Open)
WITH_STUDY = (Unlocked, Chosen, Open)


def _held(state: State) -> list:
    """What a state keeps open, in the order to close it in."""

    held = [getattr(state, "interview", None), getattr(state, "study", None)]
    return [thing for thing in held if thing is not None]


def _why_not(state: State, needs: tuple[type, ...]) -> str:
    """What to tell the person who asked for something the state does not allow."""

    if isinstance(state, NoStudy):
        return t("api.choose_study_first")
    if isinstance(state, (Locked, Preparing)) and Locked not in needs:
        return t("api.study_locked")
    if isinstance(state, Unlocked) and Chosen in needs:
        return t("api.choose_media_first")
    if needs == (Open,):
        return t("api.interview_not_open")
    return t("api.not_now")


# -- operations ----------------------------------------------------------------


class Refused(Exception):
    """The person asked for something that cannot be done; the message is for them."""


# Raised with a message for the person, by the code an operation calls.
SAID_TO_THE_PERSON = (Refused, EditError, StudyError, ExchangeError, TranscriptionError, cipher.CipherError)


@dataclass(frozen=True)
class Moved:
    """What a transition returns: the state the session is in now, and the
    reply. With `then`, the move is in two steps: the session is in `state`
    while `then` runs, and `then` returns where it ends up. `then` must not
    raise: the session would stay in between."""

    state: State
    reply: dict | None = None
    then: Callable[[], Moved] | None = None


@dataclass(frozen=True)
class Operation:
    name: str
    needs: tuple[type, ...]
    run: Callable
    moves: bool
    # Whether it asks for the shell: the window and what else is not the session.
    shell: bool


OPERATIONS: dict[str, Operation] = {}


def _register(needs: tuple[type, ...], moves: bool) -> Callable:
    def register(function: Callable) -> Callable:
        assert function.__name__ not in OPERATIONS, function.__name__
        OPERATIONS[function.__name__] = Operation(
            function.__name__, needs or ANY, function, moves, "shell" in inspect.signature(function).parameters
        )
        return function

    return register


def operation(*needs: type) -> Callable:
    """Marks a function as something the window can ask for, in these
    states (in any, if none is named). Its first argument is the state; the
    rest come from the window. A keyword-only argument `shell` is given the
    window's shell. It returns the reply, a dict, or raises."""

    return _register(needs, moves=False)


def transition(*needs: type) -> Callable:
    """An operation that may put the session in another state: it returns
    `Moved`, or a reply if it leaves the session where it is. One
    transition runs at a time."""

    return _register(needs, moves=True)


def refused(message: str) -> dict:
    return {"ok": False, "error": message}


def failed(error: BaseException) -> dict:
    """The reply to a request that raised. The error is logged as well: the
    window may not show the reply."""

    log.error("a request from the window failed", exc_info=error)
    return {"ok": False, "error": str(error)[:400]}


class Session:
    def __init__(self, shell=None) -> None:
        self._state: State = NoStudy()
        self._shell = shell
        # Held by a transition from the state it reads to the state it leaves.
        self._lock = threading.RLock()

    @property
    def state(self) -> State:
        return self._state

    def recording(self) -> Recording | None:
        """The recording that can be listened to now."""

        return getattr(self._state, "recording", None)

    def enter(self, state: State) -> None:
        """Puts the session in a state, and closes what the state before
        held and this one does not."""

        with self._lock:
            before, self._state = self._state, state
            kept = _held(state)
            for thing in _held(before):
                if not any(thing is other for other in kept):
                    thing.close()

    def close(self) -> None:
        self.enter(NoStudy())

    def call(self, name: str, *arguments) -> dict:
        """Runs an operation for the window and returns its reply."""

        found = OPERATIONS[name]
        if not found.moves:
            return self._run(found, arguments)
        with self._lock:
            return self._run(found, arguments)

    def _run(self, found: Operation, arguments: tuple) -> dict:
        state = self._state
        if not isinstance(state, found.needs):
            return refused(_why_not(state, found.needs))
        try:
            result = found.run(state, *arguments, **({"shell": self._shell} if found.shell else {}))
            while isinstance(result, Moved):
                self.enter(result.state)
                result = result.then() if result.then else (result.reply or {})
        except StaleRevision:
            # The window was showing an older transcript than the one held
            # here: the reply carries the whole current one.
            return {"ok": False, "stale": True, **state.interview.view()}
        except cipher.WrongPassword as error:
            return {"ok": False, "wrong_password": True, "error": str(error)}
        except SAID_TO_THE_PERSON as error:
            return refused(str(error))
        except Exception as error:
            return failed(error)
        return result if "ok" in result else {"ok": True, **result}
