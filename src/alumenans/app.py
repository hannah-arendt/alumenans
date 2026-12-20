"""Starts the program: a local HTTP server, then the window that shows the page.

`main` creates the session, starts the server that hands the page and the
recording's audio to the window, opens the pywebview window and blocks until
the person closes it. Then it stops a transcription that is still running
and shuts the server down.
"""

import logging
import sys
import threading

from alumenans import i18n
from alumenans.api import AppApi
from alumenans.i18n import t
from alumenans.server import SESSION_PARAMETER, SESSION_SECRET, Server
from alumenans.transcription.service import TranscriptionManager
from alumenans.window import Window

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


def show_error(message):
    """A message box that does not need pywebview: it is shown when the
    window itself could not open."""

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
    configure_windows_identity()

    window = Window()
    transcriber = TranscriptionManager()
    api = AppApi(window, transcriber)
    server = Server(api._session)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        window.show(
            f"http://127.0.0.1:{server.server_port}/?lang={i18n.get_language()}&{SESSION_PARAMETER}={SESSION_SECRET}",
            api,
        )
    except Exception as error:
        show_error(t("launch.window_failed") + "\n\n" + (str(error)[:400] or type(error).__name__))
        return 1
    finally:
        transcriber.shutdown()
        server.shutdown()
        server.server_close()
    return 0
