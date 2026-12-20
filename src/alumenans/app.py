#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
The application shell.

Brings up a server on a local address, serves the editor screen and opens
it in its own window. To the person it looks like an ordinary program:
start it, drag a file in, get to work. No command line at all.

The network is used only inside the machine (127.0.0.1). Nothing goes
out: the server listens on the loopback interface and can do nothing else.

The heavy transcription stages run in a separate process. That way, once
the transcript is ready, the memory is freed before the anonymisation
models are loaded.
"""

import logging
import os
import sys
import threading

from alumenans import i18n
from alumenans.api import AppApi
from alumenans.i18n import t
from alumenans.paths import RESOURCES
from alumenans.server import (
    Server,
    SCREEN,
    SESSION_PARAMETER,
    SESSION_SECRET,
    free_port,
)
from alumenans.transcription.service import TranscriptionManager

# The program is started through pythonw — as a window, with no console.
# There sys.stdout and sys.stderr are None, and any attempt to print
# something dies with an error inside someone else's library, often in its
# own thread. From the outside this looks like "the window didn't open and
# said nothing". We substitute a dummy: there is nowhere to print, but
# nothing to crash on either.
for _stream in ("stdout", "stderr"):
    if getattr(sys, _stream, None) is None:
        setattr(sys, _stream, open(os.devnull, "w", encoding="utf-8"))


if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


SELF_TEST_ARG = "--self-test"
ICON = RESOURCES / "ALumenans_logo.ico"
WINDOWS_APP_ID = "ALumenans.InterviewProcessing"


def configure_windows_identity():
    """Tells Windows that this process is a program of its own. Without it
    the taskbar takes the window for Python's: Python's icon, grouped with
    every other Python program."""

    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(WINDOWS_APP_ID)
    except Exception:
        pass


def open_window(url, api):
    """Opens the interface only in the program's own window."""
    try:
        import webview
        webview.settings["ALLOW_DOWNLOADS"] = True
        window = webview.create_window(
            "ALumenans",
            url,
            js_api=api,
            width=1360,
            height=900,
            min_size=(900, 600),
            # Without this the window forbids selecting text: that is
            # pywebview's default. In proofreading it goes unnoticed — the
            # fields there are editable — but in anonymisation the text is
            # read-only, and manual markup via the right mouse button didn't
            # work at all: there was nothing to select.
            text_select=True,
        )
        api._shell.window = window
        webview.start(icon=str(ICON) if ICON.exists() else None)
        return None
    except Exception as error:
        return str(error)[:400] or type(error).__name__


def show_error(message):
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("ALumenans", message)
        root.destroy()
    except Exception:
        pass


def configure_logging() -> None:
    """Errors are reported to the terminal the program was started from.

    Every module logs through the standard `logging` module, and this sets
    up the one place the messages go, the standard error stream. Started as
    a window with no console, the program has no such stream, and the
    messages go nowhere. They are deliberately not written to a file: an
    error message may quote the interview, and nothing of an interview is
    kept on disk unencrypted."""

    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def main():
    configure_logging()
    # Before anything that opens a window or downloads models: CI runs this
    # on the installed program (see self_test.py).
    if len(sys.argv) > 1 and sys.argv[1] == SELF_TEST_ARG:
        from alumenans.self_test import run as run_self_test

        return run_self_test()
    configure_windows_identity()

    if not SCREEN.exists():
        show_error(t("launch.no_screen"))
        return 1

    transcriber = TranscriptionManager()
    api = AppApi(transcriber)
    port = free_port()
    server = Server(port, api._session)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    window_error = open_window(
        f"http://127.0.0.1:{port}/?lang={i18n.get_language()}&{SESSION_PARAMETER}={SESSION_SECRET}",
        api,
    )
    transcriber.shutdown()
    server.shutdown()
    server.server_close()
    if window_error:
        show_error(t("launch.window_failed") + "\n\n" + window_error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
