"""Where the app's files are on disk, and how to start a child process.

The app reads files from one place and writes files to another:

* `RESOURCES` is inside the package. It holds the files that the app reads
  but never writes: the frontend (`PAGE`) and the icons.
* `data_dir()` is a folder of the user's own, outside the app. Everything
  that the app writes goes there: the downloaded models (`models_home`) and
  two small files that remember the interface language and the last study
  folder (`state_file`). The app never writes next to its own code.

Studies are not here: a study lives in the folder that the user chose for it.

The second half of the module is what every child process needs: which
Python to run it with, and its environment.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
RESOURCES = PACKAGE_DIR / "resources"
# The frontend: its markup, its style sheet and its scripts.
PAGE = RESOURCES / "page"

# The environment variable that names another folder for `data_dir`.
DATA_ENV_VAR = "ALUMENANS_DATA"


def data_dir() -> Path:
    """Returns the folder where the app keeps everything that it writes.

    It is the standard per-user folder for application data:

    * Windows: `%LOCALAPPDATA%\\ALumenans`
    * macOS: `~/Library/Application Support/ALumenans`
    * Linux: `$XDG_DATA_HOME/ALumenans`, which is `~/.local/share/ALumenans`
      unless the user set that variable

    It is the same folder however the app was started: installed, or from
    a checkout. Set `ALUMENANS_DATA` to use another folder, for example in
    a test. The folder may not exist yet.

    The Mac launcher and the Windows installer name the same folders, so a
    change here must be made there too."""

    named = os.environ.get(DATA_ENV_VAR, "").strip()
    if named:
        return Path(named).expanduser().resolve()
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "ALumenans"


def state_file(name: str) -> Path:
    """Returns the path of a small file in `data_dir()`, such as
    `.ui-language`. Create the folder before writing the file."""

    return data_dir() / name


def models_home() -> Path:
    """Returns the folder that holds the downloaded models. Each model has
    a folder of its own inside it (see `alumenans.models`)."""

    return data_dir() / "models"


def worker_python() -> Path:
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


def child_environment(base: dict | None = None) -> dict:
    """Returns the environment for a child process.

    A child is started as a module of the package (`python -m alumenans…`),
    so it must be able to import the package. The folder that contains the
    package is therefore put first in `PYTHONPATH`. The child is also told
    the interface language, so that its messages match the window's.

    A child is given no working directory, and does not need one: every
    path is passed to it in full."""

    environment = dict(os.environ if base is None else base)
    previous = environment.get("PYTHONPATH", "")
    environment["PYTHONPATH"] = str(PACKAGE_DIR.parent) + (os.pathsep + previous if previous else "")
    from alumenans import i18n

    environment[i18n.ENV_VAR] = i18n.get_language()
    return environment
