"""Where the app's files are on disk.

The app reads files from one place and writes files to another:

* `RESOURCES` is inside the package. It holds the files that the app reads
  but never writes: the frontend (`PAGE`) and the icons.
* `data_dir()` is a folder of the user's own, outside the app. Everything
  that the app writes goes there: the downloaded models (`models_home`) and
  two small files that remember the interface language and the last study
  folder (`state_file`). The app never writes next to its own code.

Studies are not here: a study lives in the folder that the user chose for it.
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
