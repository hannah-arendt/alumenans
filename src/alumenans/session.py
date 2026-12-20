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
    """An unlocked study: its folder, the secret every file of it opens
    with, its file, the language of its recordings, and the detectors of
    that language, loaded ahead of the search."""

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
    # The files, each with its start in the time of the whole interview.
    parts: tuple[dict, ...]

    @classmethod
    def of(cls, paths) -> Recording:
        # Resolved, so that a file is the same file however it was reached.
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
    """No folder is chosen."""


@dataclass(frozen=True)
class Locked:
    """A folder is chosen. Nothing in it is read until its password is given."""

    folder: Path
    # Why the study is locked again, if the models of its language did not come.
    problem: str = ""


@dataclass(frozen=True)
class Preparing:
    """The password was right, and the models of the study's language are
    being downloaded. No interview file is read before that is over."""

    study: Study


@dataclass(frozen=True)
class Unlocked:
    """The study is open and nothing in it is chosen."""

    study: Study
    # Why what was asked of an interview of the list did not happen, if it
    # did not: its transcription anew, say.
    problem: str = ""


@dataclass(frozen=True)
class Chosen:
    """A recording is chosen, and no work on it is open."""

    study: Study
    recording: Recording
    # Why its transcription did not end in an interview, if it did not.
    problem: str = ""


@dataclass(frozen=True)
class Transcribing:
    """The recording is being transcribed. The interview that is made when
    it is over gets this name; none keeps the name the recording's
    interview had, or takes the recording's."""

    study: Study
    recording: Recording
    name: str = ""


@dataclass(frozen=True)
class Open:
    """An interview is being worked on, with its recording if it is there."""

    study: Study
    interview: OpenInterview
    recording: Recording | None


State = NoStudy | Locked | Preparing | Unlocked | Chosen | Transcribing | Open
ANY = (NoStudy, Locked, Preparing, Unlocked, Chosen, Transcribing, Open)
WITH_STUDY = (Unlocked, Chosen, Transcribing, Open)
# Where another folder, recording or interview may be chosen.
AT_REST = (Unlocked, Chosen, Open)


def _held(state: State) -> list:
    """What a state keeps open, in the order to close it in."""

    held = [getattr(state, "interview", None), getattr(state, "study", None)]
    return [thing for thing in held if thing is not None]


def _why_not(state: State, needs: tuple[type, ...]) -> str:
    """What to tell the person who asked for something the state does not allow."""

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
    """The person asked for something that cannot be done; the message is for them."""


# Raised with a message for the person, by the code an operation calls.
SAID_TO_THE_PERSON = (Refused, StudyError, TranscriptionError, cipher.CipherError)


@dataclass(frozen=True)
class Moved:
    """What a transition returns: the state the session is in now, and the
    reply. `then`, if given, runs once the session is in `state` and before
    anything else can move it: the place to start what will move it on
    later, from a thread (`Session.move`). It may return another `Moved`,
    if that could not be started. It must not raise: the session would
    stay in a state nothing leads out of."""

    state: State
    reply: dict | None = None
    then: Callable[[], Moved | None] | None = None


@dataclass(frozen=True)
class Operation:
    name: str
    needs: tuple[type, ...]
    run: Callable
    moves: bool
    # What the window gives: each argument's name, its type, and what it is
    # when left out (`inspect.Parameter.empty` if it may not be).
    arguments: tuple[tuple[str, object, object], ...]
    # What it asks for besides: "window" (for a system dialog),
    # "transcriber" (the transcription manager) and "session" (to move it
    # later, from a thread).
    wants: tuple[str, ...]

    def converted(self, given: tuple) -> list:
        """What the window sent, as the types the operation declares. An
        argument the window sent as null is one it left out."""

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
    """A value that came from the page as JSON, as the type `wanted`."""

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
    """Marks a function as something the window can ask for, in these
    states (in any, if none is named). Its first argument is the state; the
    rest come from the window, and are converted to the types they are
    annotated with (`_as`). A keyword-only argument `window` is given the
    `Window`, one named `transcriber` the transcription manager, and one
    named `session` the session. It returns the
    reply, a dict, or raises."""

    return _register(needs, moves=False)


def transition(*needs: type) -> Callable:
    """An operation that may put the session in another state: it returns
    `Moved`, or a reply if it leaves the session where it is. One
    transition runs at a time."""

    return _register(needs, moves=True)


# Every reply is {"ok": True, ...} or {"ok": False, "kind": ..., "error": ...}.
# The kinds: "refused" (it cannot be done, and the error says why to the
# person), "stale" (the window showed an older interview; the reply carries
# the current one), "wrong_password", and "failed" (nobody expected it).


def refused(message: str) -> dict:
    return {"ok": False, "kind": "refused", "error": message}


def failed(error: BaseException) -> dict:
    """The reply to a request that raised. The error is logged as well: the
    window may not show the reply."""

    log.error("a request from the window failed", exc_info=error)
    return {"ok": False, "kind": "failed", "error": str(error)[:400]}


class Session:
    def __init__(self, window=None, transcriber=None, view: Callable[[Session], dict] | None = None) -> None:
        self._state: State = NoStudy()
        self._window = window
        self._transcriber = transcriber
        # What the window is told of the session (`operations.view`).
        self._view = view
        # Counts the states the session has been in: the window says the
        # number it last heard, and is told the session again if it moved.
        self.version = 0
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
        """Moves the session on from a thread: to the state `make` returns,
        unless the session has left `before` meanwhile (the person chose
        another folder, say), in which case nothing happens."""

        with self._lock:
            if self._state is before:
                self.enter(make())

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
        given = {"window": self._window, "transcriber": self._transcriber, "session": self}
        try:
            result = found.run(state, *found.converted(arguments), **{name: given[name] for name in found.wants})
            while isinstance(result, Moved):
                self.enter(result.state)
                result = (result.then() if result.then else None) or result.reply or {}
        except StaleRevision:
            # The window was showing an older transcript than the one held
            # here: the reply carries the whole current one.
            return {"ok": False, "kind": "stale", **state.interview.view()}
        except cipher.WrongPassword as error:
            return {"ok": False, "kind": "wrong_password", "error": str(error)}
        except EditError as error:
            # Its own message is not for the person: it names turns and words by number.
            log.warning("%s: %s", found.name, error)
            return refused(t(error.reason))
        except SAID_TO_THE_PERSON as error:
            return refused(str(error))
        except Exception as error:
            return failed(error)
        if self._state is not state and self._view:
            # The window is told where the session is now with the reply.
            result = {**result, "session": self.view()}
        if result.get("ok", True):
            return {"ok": True, **result}
        # What the transcription manager and the like answer with.
        return {"kind": "refused", **result}
