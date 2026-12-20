"""The program's window, and what an operation may use besides the session:
the system dialogs the window opens, and the transcription manager, which
lives exactly as long as the window."""

import os
from pathlib import Path

from alumenans.i18n import t
from alumenans.paths import RESOURCES
from alumenans.session import Refused
from alumenans.transcription.service import TranscriptionManager

ICON = RESOURCES / "ALumenans_logo.ico"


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


class Window:
    def __init__(self, transcriber=None) -> None:
        self.transcriber = transcriber or TranscriptionManager()
        # pywebview's window, once it is shown.
        self.webview = None

    def show(self, url: str, api) -> None:
        """Opens the window on the page at `url`, with `api` as the object
        the page calls, and blocks until the person closes it."""

        import webview

        webview.settings["ALLOW_DOWNLOADS"] = True
        self.webview = webview.create_window(
            "ALumenans",
            url,
            js_api=api,
            width=1360,
            height=900,
            min_size=(900, 600),
            # pywebview forbids selecting text by default, and marking
            # personal data by hand starts with a selection.
            text_select=True,
        )
        webview.start(icon=str(ICON) if ICON.exists() else None)

    def close(self) -> None:
        """Stops a transcription that is still running."""

        self.transcriber.shutdown()

    def ask(self, kind: str, **options) -> Path | None:
        """Opens a system dialog, "folder", "open" or "save", and returns
        the path the person chose, or None if they closed it. The one
        place a dialog's answer is read."""

        if self.webview is None:
            raise Refused(t("api.window_not_ready"))
        import webview

        return chosen_path(self.webview.create_file_dialog(getattr(webview.FileDialog, kind.upper()), **options))
