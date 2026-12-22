"""Jobs: the work that the app does in a child process (such as transcription or download).

The module has three parts:

* `python` and `environment` say how to start any child process.
* `Job` is the backend's side of a job. It starts the child, follows what
  the child reports, and can stop it.
* `Reporter` is the child's side. The child uses it to report.

The two sides talk in JSON Lines on the child's standard output. There are
three kinds of message:

* `{"type": "progress", "message": "...", "fraction": 0.4}` says how far
  the job is. The message is a sentence for the user. The fraction is the
  fraction of the whole job, and is left out while that is not known.
* `{"type": "error", "message": "..."}` says why the job failed. The
  child then exits with a code that is not 0.
* `{"type": "result", ...}` carries what the job produced. A child sends
  it at most once.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from alumenans import i18n
from alumenans.paths import PACKAGE_DIR

log = logging.getLogger(__name__)

# A flag for starting a process on Windows. Without it, a windowed app that
# starts a console program shows a black console window for a moment. It
# does not exist on other systems.
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# -- how to start a child process ---------------------------------------------


def python() -> Path:
    """Returns the Python interpreter to start a child process with.

    It is the interpreter that runs the app. On Windows the app runs under
    `pythonw.exe`, which has no console; the child gets `python.exe` from
    the same folder instead."""

    # Without resolve(): in a virtualenv, python is a symlink to the base
    # interpreter, and following it starts the child outside the venv,
    # without the venv's packages ("No module named 'natasha'").
    executable = Path(sys.executable).absolute()
    if executable.name.lower() == "pythonw.exe":
        console = executable.with_name("python.exe")
        if console.is_file():
            return console
    return executable


def environment(base: dict | None = None) -> dict:
    """Returns the environment for a child process.

    A child is started as a module of the package (`python -m alumenans…`),
    so it must be able to import the package. The folder that contains the
    package is therefore put first in `PYTHONPATH`. The child is also told
    the interface language, so that its messages match the window's, and to
    read and write UTF-8.

    A child is given no working directory, and does not need one: every
    path is passed to it in full."""

    environment = dict(os.environ if base is None else base)
    previous = environment.get("PYTHONPATH", "")
    environment["PYTHONPATH"] = str(PACKAGE_DIR.parent) + (os.pathsep + previous if previous else "")
    environment[i18n.ENV_VAR] = i18n.get_language()
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["PYTHONUTF8"] = "1"
    return environment


# -- the backend's side --------------------------------------------------------


@dataclass(frozen=True)
class Ended:
    """How a job ended.

    The status is "done" if the child exited with code 0, "stopped" if the
    job was closed while the child was running, and "failed" otherwise."""

    status: Literal["done", "stopped", "failed"]
    # The child's "result" message, if it sent one.
    result: dict | None = None
    # Why the job failed, as far as the child said. It may be empty.
    error: str = ""


class Job:
    """Runs one child process and follows it until it ends.

    `arguments` are the command-line arguments that follow the
    interpreter, for example `["-m", "alumenans.models", "ru"]`.

    A typical life cycle is: `start` a job,
    read its `progress` while it runs, and `close` it to stop it."""

    def __init__(self, arguments: list[str]) -> None:
        self._arguments = list(arguments)
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._closed = False
        self._snapshot: dict = {"message": "", "fraction": None, "started_at": None}

    def start(self, ended: Callable[[Ended], None]) -> None:
        """Starts the child process and returns at once.

        `ended` is called exactly once, on a thread of the job, when the
        process has exited or could not be started. This method never
        raises."""

        with self._lock:
            self._snapshot["started_at"] = time.time()
        threading.Thread(target=self._run, args=(ended,), daemon=True, name="job").start()

    def progress(self) -> dict:
        """Returns the job's snapshot: how far the job is at this moment.

        The snapshot is a dict with three keys. `message` is the sentence
        that the child last reported. `fraction` is the fraction of the
        whole job, from 0 to 1, or None while it is not known; it never
        decreases. `started_at` is the time at which the job started, in
        seconds since the epoch, or None before that."""

        with self._lock:
            return dict(self._snapshot)

    def close(self) -> None:
        """Stops the job: terminates the child process if it is running.

        Returns without waiting for the process to exit. Calling it before
        `start`, after the process has exited, or twice does no harm."""

        with self._lock:
            process = self._process
            if process is not None and process.poll() is not None:
                return
            self._closed = True
        if process is not None:
            _terminate(process)

    def _run(self, ended: Callable[[Ended], None]) -> None:
        try:
            end = self._follow()
        except Exception:
            # The child may still be running: stop it, and still tell the
            # owner. The owner has a sentence for a failure without a reason.
            log.exception("a job was not followed to its end")
            self.close()
            end = Ended("failed")
        try:
            ended(end)
        except Exception:
            log.exception("the end of a job was not handled")

    def _follow(self) -> Ended:
        """Runs the child process to its end and returns how it ended."""

        with self._lock:
            if self._closed:
                return Ended("stopped")
        try:
            process = subprocess.Popen(
                [str(python()), *self._arguments],
                stdin=subprocess.DEVNULL,
                # Two pipes: a result can be one very long line on standard
                # output, and a library's message on standard error must
                # not be able to land inside it.
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=environment(),
                creationflags=CREATE_NO_WINDOW,
            )
        except OSError:
            # The interpreter is not there. On a Mac this happens when the
            # app was opened from the Downloads folder: the system runs it
            # from a temporary copy, and may delete that copy while the
            # app is running.
            log.exception("a job could not be started")
            return Ended("failed", error=i18n.t("jobs.files_unavailable"))
        with self._lock:
            self._process = process
            closed = self._closed
        if closed:
            _terminate(process)

        # The last lines that the child wrote outside the protocol. They
        # explain a failure if the child sent no error message.
        noise: list[str] = []
        noise_lock = threading.Lock()

        def remember(raw_line: str) -> None:
            line = raw_line.strip()
            if line:
                log.info("job: %s", line)
                with noise_lock:
                    noise.append(line)
                    del noise[:-8]

        assert process.stdout is not None and process.stderr is not None
        # Standard error is read all the time. Otherwise a talkative
        # library would fill the pipe, and the child would stall.
        errors = threading.Thread(target=lambda: [remember(line) for line in process.stderr], daemon=True)
        errors.start()
        result = None
        error = ""
        for raw_line in process.stdout:
            try:
                event = json.loads(raw_line)
                kind = event.get("type")
            except (json.JSONDecodeError, AttributeError):
                # Not a message of the protocol: a traceback, or what the
                # argument parser printed. A result line that was cut off
                # when the child died also lands here, and so never
                # becomes a result.
                remember(raw_line)
                continue
            if kind == "progress":
                self._heard(event)
            elif kind == "error":
                error = str(event.get("message") or "")
            elif kind == "result":
                result = event
        process.stdout.close()
        code = process.wait()
        errors.join(timeout=5)
        process.stderr.close()

        with self._lock:
            closed = self._closed
        if closed:
            return Ended("stopped")
        if code == 0:
            return Ended("done", result)
        with noise_lock:
            said = " ".join(noise[-3:])
        return Ended("failed", error=(error or said)[:600])

    def _heard(self, event: dict) -> None:
        """Puts a progress message of the child into the snapshot."""

        try:
            fraction = max(0.0, min(1.0, float(event["fraction"])))
        except (KeyError, TypeError, ValueError):
            fraction = None
        with self._lock:
            self._snapshot["message"] = str(event.get("message") or "")
            before = self._snapshot["fraction"]
            if fraction is not None and (before is None or fraction > before):
                self._snapshot["fraction"] = fraction


def _terminate(process: subprocess.Popen) -> None:
    try:
        process.terminate()
    except OSError:
        # The process has exited in the meantime.
        pass


# -- the child's side ----------------------------------------------------------


def open_channel():
    """Returns a stream for the child's reports, and points file descriptor
    1 at standard error.

    Libraries write to standard output too, sometimes from their own
    threads and straight to the descriptor. A line of theirs inside a long
    result message would lose the result. So the reports get a private
    copy of the descriptor, and descriptor 1 (with Python's `sys.stdout` on
    it) becomes standard error. Call it only in a child process: it rewires
    the whole process."""

    sys.stdout.flush()
    try:
        private = os.dup(1)
        os.dup2(2, 1)
    except OSError:
        # There is no usable standard error (a detached run): keep the
        # plain standard output.
        return sys.stdout
    return os.fdopen(private, "w", encoding="utf-8", errors="replace", buffering=1)


class Reporter:
    """Writes a child's reports, one JSON object per line.

    `stream` is where the reports go, usually what `open_channel`
    returned. Without it they go to `sys.stdout`."""

    def __init__(self, stream=None) -> None:
        self._stream = stream
        # A child may report from several threads, and one message must
        # never cut into another.
        self._lock = threading.Lock()

    def send(self, event: dict) -> None:
        # Compact: a result can be one long line, and only the app reads it.
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            stream = self._stream or sys.stdout
            stream.write(line + "\n")
            stream.flush()

    def progress(self, message: str, fraction: float | None = None) -> None:
        """Reports how far the job is. `fraction` is the fraction of the
        whole job, or None if that is not known."""

        event: dict = {"type": "progress", "message": message}
        if fraction is not None:
            event["fraction"] = max(0.0, min(1.0, float(fraction)))
        self.send(event)

    def result(self, **fields) -> None:
        """Reports what the job produced."""

        self.send({"type": "result", **fields})

    def error(self, message: str) -> None:
        """Reports why the job failed. The child should then exit with a
        code that is not 0."""

        self.send({"type": "error", "message": message})
