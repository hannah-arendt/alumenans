"""The shell: what an operation may use that is not the session. The
window, for the system's dialogs, and the transcription manager."""

import os
import threading
from pathlib import Path

from alumenans.i18n import t
from alumenans.session import Refused


def chosen_paths(selected) -> list[Path]:
    """Paths from the system file-picker window.

    pywebview answers in different ways: the save dialog returns a single
    string, the file or folder picker returns a sequence. A string is
    easily mistaken for a sequence, and then the first element turns out
    to be the first character of the path. On the Mac that is "/", and
    the program tries to write to the root of the disk."""

    if not selected:
        return []
    if isinstance(selected, (str, bytes, os.PathLike)):
        return [Path(os.fsdecode(selected))]
    return [Path(os.fsdecode(path)) for path in selected]


def chosen_path(selected) -> Path | None:
    paths = chosen_paths(selected)
    return paths[0] if paths else None


class Shell:
    def __init__(self, transcriber, ready_callback=None) -> None:
        self.transcriber = transcriber
        self.window = None
        self._ready_callback = ready_callback
        self._ready = False
        self._ready_lock = threading.Lock()

    def ask(self, kind: str, **options) -> Path | None:
        """Opens a system dialog, "folder", "open" or "save", and returns
        the path the person chose, or None if they closed it. The one
        place a dialog's answer is read."""

        if self.window is None:
            raise Refused(t("api.window_not_ready"))
        import webview

        return chosen_path(self.window.create_file_dialog(getattr(webview.FileDialog, kind.upper()), **options))

    def transcribing(self) -> bool:
        return self.transcriber.status()["status"] in {"running", "cancelling"}

    def show(self) -> None:
        """Shows the window, once: the page says when it is ready."""

        with self._ready_lock:
            if self._ready:
                return
            self._ready = True
        if self.window is not None:
            self.window.show()
        if self._ready_callback is not None:
            self._ready_callback()
