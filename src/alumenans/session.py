"""The session: the backend's record of where the user is in the app.

The session is a state machine. Its states are the classes `NoStudy`,
`Locked`, `Preparing`, `Unlocked`, `Chosen`, `Transcribing` and `Open`.
Each state is immutable and has fields for exactly the things that exist
in that state. For example, only `Open` has an interview.

An operation is a function that the frontend can call. Each operation
declares the states in which it may run. `Session.call` is the only code
that reads or replaces the current state: it checks the state, runs the
operation, and converts the result, or any exception, into a reply for the
frontend.
"""

from __future__ import annotations

import inspect
import logging
import threading
import time
import types
import typing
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
from alumenans.storage.study_store import StudyError, StudyStore, study_path_for
from alumenans.transcription.core import TranscriptionError, probe_media_duration

log = logging.getLogger(__name__)


# -- what the states hold ------------------------------------------------------


class Study:
    """An unlocked study.

    It holds the study's folder, the secret that decrypts its files, the
    open study file, the language of its recordings, and the background
    loading of that language's detectors of personal data."""

    def __init__(self, folder: Path, secret: StudySecret, store: StudyStore, language: Language) -> None:
        self.folder = folder
        self.secret = secret
        self.language = language
        self.id = store.ensure_study()
        self.loading = Loading()
        # What the window shows of the study: its title and its interviews. Made when the study is unlocked and again when the list of
        # its interviews has changed (`operations.study.listed`).
        self.listing: dict = {}
        self._store = store
        # pywebview runs every call from the frontend on a new thread, but the
        # study file is a single connection, so a lock guards it. The lock is
        # re-entrant so that a nested use does not deadlock.
        self._lock = threading.RLock()

    @classmethod
    def open(cls, folder: Path, secret: StudySecret, language: str | None = None) -> Study:
        """Opens the study in `folder`. If `language` (a language code) is
        given, the study file is created first, for recordings in that
        language."""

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
        """Yields the study file. Only one caller can use it at a time."""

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
    """The audio files of one interview.

    Usually there is one file. An interview that was interrupted is recorded
    as several files. The player loads each file separately, but the
    transcript treats them as one continuous recording."""

    paths: tuple[Path, ...]
    # Included in the audio URL, so that the player does not reuse cached
    # audio from a recording that was chosen earlier.
    token: str
    # One entry per file, with the time at which that file starts within
    # the whole interview.
    parts: tuple[dict, ...]

    @classmethod
    def of(cls, paths) -> Recording:
        # Paths are resolved so that the same file always compares equal,
        # whichever way it was reached.
        paths = tuple(Path(path).resolve() for path in paths)
        parts = []
        start = 0.0
        for index, path in enumerate(paths):
            length = probe_media_duration(path) or 0.0
            parts.append(
                {"index": index, "name": path.name, "start": round(start, 3), "duration": round(length, 3)}
            )
            start += length
        return cls(paths, f"{time.time_ns():x}", tuple(parts))

    @property
    def first(self) -> Path:
        return self.paths[0]


# -- the states ----------------------------------------------------------------


@dataclass(frozen=True)
class NoStudy:
    """No study folder is chosen."""


@dataclass(frozen=True)
class Locked:
    """A folder is chosen, but nothing in it is read until the user enters
    the password."""

    folder: Path
    # Why the study is locked again, if the models required to work with it did not come.
    problem: str = ""


@dataclass(frozen=True)
class Preparing:
    """The password was right, and the models required to work with the study are
    being downloaded. No interview file is read before that is over."""

    study: Study


@dataclass(frozen=True)
class Unlocked:
    """The study is unlocked, and no recording or interview is chosen."""

    study: Study
    # Set when an action on an interview in the list failed (for example,
    # transcribing it again): the reason, to show to the user.
    problem: str = ""


@dataclass(frozen=True)
class Chosen:
    """A recording is chosen for transcription. No interview is open."""

    study: Study
    recording: Recording
    # Set when transcription did not produce an interview: the reason.
    problem: str = ""


@dataclass(frozen=True)
class Transcribing:
    """The recording is being transcribed.

    `name` is the name for the interview that the transcription will
    create. If it is empty, the new interview keeps the name of the
    interview that this recording already had, or, if it had none, takes
    the name of the recording."""

    study: Study
    recording: Recording
    name: str = ""


@dataclass(frozen=True)
class Open:
    """An interview is open. `recording` is None if its audio files are
    not available."""

    study: Study
    interview: OpenInterview
    recording: Recording | None


State = NoStudy | Locked | Preparing | Unlocked | Chosen | Transcribing | Open
ANY = (NoStudy, Locked, Preparing, Unlocked, Chosen, Transcribing, Open)
WITH_STUDY = (Unlocked, Chosen, Transcribing, Open)
# The states in which the user may choose another folder, recording or interview.
AT_REST = (Unlocked, Chosen, Open)


def _held(state: State) -> list:
    """Returns the things that a state keeps open, in the order in which
    they must be closed."""

    held = [getattr(state, "interview", None), getattr(state, "study", None)]
    return [thing for thing in held if thing is not None]


def _why_not(state: State, needs: tuple[type, ...]) -> str:
    """Returns the message for a user who asked for something that the
    current state does not allow."""

    if isinstance(state, NoStudy):
        return t("api.choose_study_first")
    if isinstance(state, Transcribing):
        return t("api.stop_transcription_first")
    if isinstance(state, (Locked, Preparing)) and Locked not in needs:
        return t("api.study_locked")
    if isinstance(state, Unlocked) and Chosen in needs:
        return t("api.choose_media_first")
    if needs == (Open,):
        return t("api.interview_not_open")
    return t("api.not_now")


# -- operations ----------------------------------------------------------------


class Refused(Exception):
    """The user asked for something that cannot be done. The message is
    shown to the user."""


# Exceptions whose message is written for the user. Code that an operation
# calls raises them.
SAID_TO_THE_PERSON = (Refused, StudyError, TranscriptionError, cipher.CipherError)


@dataclass(frozen=True)
class Moved:
    """What a transition returns: the new state of the session, and the reply.

    `then`, if given, is called right after the session enters `state`,
    before any other operation can change it. Use it to start background
    work that will change the state again later, from a thread (see
    `Session.move`). `then` may return another `Moved` if the work could
    not be started. It must not raise, because the session would be stuck
    in a state that nothing leads out of."""

    state: State
    reply: dict | None = None
    then: Callable[[], Moved | None] | None = None


@dataclass(frozen=True)
class Operation:
    name: str
    needs: tuple[type, ...]
    run: Callable
    moves: bool
    # The arguments that the frontend passes. For each: its name, its type,
    # and its default value (`inspect.Parameter.empty` if it is required).
    arguments: tuple[tuple[str, object, object], ...]
    # The extra objects that the operation asks for, by name: "window" (to
    # open a system dialog), "transcriber" (the transcription manager) and
    # "session" (to change the state later, from a thread).
    wants: tuple[str, ...]

    def converted(self, given: tuple) -> list:
        """Converts the arguments that the frontend sent to the types that
        the operation declares. A null from the frontend counts as an
        argument that was left out."""

        if len(given) > len(self.arguments):
            raise TypeError(f"{self.name} takes {len(self.arguments)} arguments, not {len(given)}")
        values = []
        for (name, wanted, default), value in zip(self.arguments, given):
            if value is None and default is not inspect.Parameter.empty:
                values.append(default)
                continue
            try:
                values.append(_as(value, wanted))
            except (TypeError, ValueError):
                raise TypeError(f"{self.name}: {name} is not {wanted}: {value!r}") from None
        return values


def _as(value, wanted):
    """Converts `value`, which arrived from the frontend as JSON, to the
    type `wanted`. Raises TypeError or ValueError if it does not fit."""

    if wanted is inspect.Parameter.empty or wanted is typing.Any:
        return value
    origin, inner = typing.get_origin(wanted), typing.get_args(wanted)
    if origin in (typing.Union, types.UnionType):
        if value is None and type(None) in inner:
            return None
        [wanted] = [kind for kind in inner if kind is not type(None)]
        return _as(value, wanted)
    if origin is list:
        if not isinstance(value, (list, tuple)):
            raise TypeError
        return [_as(item, inner[0]) for item in value]
    if origin is tuple:
        if not isinstance(value, (list, tuple)) or len(value) != len(inner):
            raise TypeError
        return tuple(_as(item, kind) for item, kind in zip(value, inner))
    if wanted is bool:
        return bool(value)
    if wanted in (int, float):
        # JSON has one kind of number, and a choice in a list arrives as text.
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise TypeError
        return wanted(value)
    if not isinstance(value, wanted):
        raise TypeError
    return value


OPERATIONS: dict[str, Operation] = {}


def _register(needs: tuple[type, ...], moves: bool) -> Callable:
    """Returns the decorator behind `operation` and `transition`. The
    decorator reads the function's signature and adds the function to
    `OPERATIONS`."""

    def register(function: Callable) -> Callable:
        assert function.__name__ not in OPERATIONS, function.__name__
        parameters = list(inspect.signature(function).parameters.values())[1:]
        types_ = typing.get_type_hints(function)
        OPERATIONS[function.__name__] = Operation(
            function.__name__,
            needs or ANY,
            function,
            moves,
            tuple(
                (item.name, types_.get(item.name, item.empty), item.default)
                for item in parameters
                if item.kind is item.POSITIONAL_OR_KEYWORD
            ),
            tuple(item.name for item in parameters if item.kind is item.KEYWORD_ONLY),
        )
        return function

    return register


def operation(*needs: type) -> Callable:
    """Marks a function as an operation: something the frontend can call.

    `needs` lists the states in which the operation may run. If none is
    given, it may run in any state. The function's first argument is the
    current state. Its other positional arguments come from the frontend
    and are converted to their annotated types (see `_as`). It may also
    declare keyword-only arguments named `window`, `transcriber` or
    `session`, and receives the corresponding object in each. It returns
    the reply as a dict, or raises."""

    return _register(needs, moves=False)


def transition(*needs: type) -> Callable:
    """Marks an operation that may change the state of the session.

    It returns a `Moved`, or a plain reply if it leaves the state as it
    is. Only one transition runs at a time."""

    return _register(needs, moves=True)


# Every reply is {"ok": True, ...} or {"ok": False, "kind": ..., "error": ...}.
# The kinds are:
# - "refused": the request cannot be done, and the error tells the user why;
# - "stale": the frontend was showing an outdated interview, and the reply
#   carries the current one;
# - "wrong_password";
# - "failed": an unexpected error.


def refused(message: str) -> dict:
    return {"ok": False, "kind": "refused", "error": message}


def failed(error: BaseException) -> dict:
    """Makes the reply for an operation that raised an unexpected error.
    The error is also logged, because the frontend may not show the reply."""

    log.error("a request from the window failed", exc_info=error)
    return {"ok": False, "kind": "failed", "error": str(error)[:400]}


class Session:
    """Holds the current state, and is the one place that runs operations."""

    def __init__(self, window=None, transcriber=None, view: Callable[[Session], dict] | None = None) -> None:
        self._state: State = NoStudy()
        self._window = window
        self._transcriber = transcriber
        # A function that describes the session for the frontend (`operations.view`).
        self._view = view
        # The number of state changes so far. The frontend sends the last
        # number it saw, and is sent the session's view again if the number
        # has changed.
        self.version = 0
        # A transition holds this lock for its whole run, from reading the
        # state to replacing it.
        self._lock = threading.RLock()

    @property
    def state(self) -> State:
        return self._state

    def recording(self) -> Recording | None:
        """Returns the recording that the player can play now, or None."""

        return getattr(self._state, "recording", None)

    def enter(self, state: State) -> None:
        """Puts the session in `state`. Closes whatever the previous state
        held that the new state does not hold."""

        with self._lock:
            before, self._state = self._state, state
            self.version += 1
            kept = _held(state)
            for thing in _held(before):
                if not any(thing is other for other in kept):
                    thing.close()

    def close(self) -> None:
        self.enter(NoStudy())

    def view(self) -> dict:
        return self._view(self) if self._view else {}

    def move(self, before: State, make: Callable[[], State]) -> None:
        """Changes the state from a background thread, to the state that
        `make` returns. Does nothing if the session has left `before` in
        the meantime (for example, because the user chose another folder)."""

        with self._lock:
            if self._state is before:
                self.enter(make())

    def call(self, name: str, *arguments) -> dict:
        """Runs the operation called `name` for the frontend and returns
        its reply."""

        found = OPERATIONS[name]
        if not found.moves:
            return self._run(found, arguments)
        with self._lock:
            return self._run(found, arguments)

    def _run(self, found: Operation, arguments: tuple) -> dict:
        state = self._state
        if not isinstance(state, found.needs):
            return refused(_why_not(state, found.needs))
        given = {"window": self._window, "transcriber": self._transcriber, "session": self}
        try:
            result = found.run(state, *found.converted(arguments), **{name: given[name] for name in found.wants})
            while isinstance(result, Moved):
                self.enter(result.state)
                result = (result.then() if result.then else None) or result.reply or {}
        except StaleRevision:
            # The frontend was showing an older transcript than the backend
            # holds. The reply carries the whole current one.
            return {"ok": False, "kind": "stale", **state.interview.view()}
        except cipher.WrongPassword as error:
            return {"ok": False, "kind": "wrong_password", "error": str(error)}
        except EditError as error:
            # The message of an EditError is not written for the user: it
            # refers to turns and words by number.
            log.warning("%s: %s", found.name, error)
            return refused(t(error.reason))
        except SAID_TO_THE_PERSON as error:
            return refused(str(error))
        except Exception as error:
            return failed(error)
        if self._state is not state and self._view:
            # Attach the session's new view, so that the frontend learns of
            # the change with this reply.
            result = {**result, "session": self.view()}
        if result.get("ok", True):
            return {"ok": True, **result}
        # The transcription manager and similar code return a dict with
        # "ok": False instead of raising.
        return {"kind": "refused", **result}
