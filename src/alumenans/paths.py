#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Where things live: one place instead of `Path(__file__)` in every module.

The program distinguishes three folders.

* PACKAGE_DIR — the `alumenans` package itself, code only.
* RESOURCES — what the program reads but does not write: the screen,
  icons, the dictionary of names. Travels together with the package.
* INSTALL_ROOT — the folder the package lives in: `{app}` for an installed
  program, `src/` in a working copy. Next to it the program keeps its
  state — the last folder, the interface language — and, if it can
  write there, the models. It was like this before the package too, so
  already installed copies lose nothing when they update.

The ALUMENANS_HOME environment variable overrides INSTALL_ROOT — for
tests and for running from a folder that cannot be written to.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
RESOURCES = PACKAGE_DIR / "resources"
# The window's page: its markup, its style sheet and its scripts.
PAGE = RESOURCES / "page"
INSTALL_ROOT = (
    Path(os.environ["ALUMENANS_HOME"]).expanduser().resolve()
    if os.environ.get("ALUMENANS_HOME", "").strip()
    else PACKAGE_DIR.parent
)


def state_file(name: str) -> Path:
    """A file the program keeps next to itself (the last folder, the interface language)."""

    return INSTALL_ROOT / name


def models_home() -> Path:
    """Where the models live, each in a folder of its own
    (`alumenans.models`): next to the program, if it is writable.

    On the Mac the program usually ends up in /Applications, which an
    ordinary user cannot write to, while the models are large and are
    downloaded. In that case they go to the Application Support folder in
    the home directory. ALUMENANS_MODELS names another folder."""

    if os.environ.get("ALUMENANS_MODELS", "").strip():
        return Path(os.environ["ALUMENANS_MODELS"]).expanduser().resolve()
    beside = INSTALL_ROOT / "models"
    if beside.is_dir() or os.access(INSTALL_ROOT, os.W_OK):
        return beside
    if sys.platform == "darwin":
        home = Path.home() / "Library" / "Application Support" / "ALumenans"
    else:
        home = Path.home() / ".alumenans"
    return home / "models"


def worker_python() -> Path:
    """The interpreter a child process is started with: this one, or its
    console twin when the program runs without a console."""

    # Without resolve(): in a virtualenv, python is a symlink to the base
    # interpreter, and following it starts the child outside the venv,
    # without the venv's packages ("No module named 'natasha'").
    executable = Path(sys.executable).absolute()
    if executable.name.lower() == "pythonw.exe":
        console = executable.with_name("python.exe")
        if console.is_file():
            return console
    return executable


def existing_directory(path: str | Path) -> str | None:
    """Working directory for the child process, but only if it still exists.

    On a Mac, an app launched from Downloads may be run by the system from
    its own copy, which it makes and removes by itself. The program's
    folder then disappears while it is running, and starting the child
    process fails with "[Errno 2] No such file or directory", with no hint
    of what happened.

    The child process doesn't need a working directory: all paths are
    passed to it in full, and it finds its own folder from its location."""

    try:
        return str(path) if Path(path).is_dir() else None
    except OSError:
        return None


def child_environment(base: dict | None = None) -> dict:
    """Environment for a child process in which `python -m alumenans…` finds the package.

    Child processes are started as modules of the package, not as files: a
    file inside the package that is run directly cannot see its neighbours.
    So that `-m` works from any working folder (or with none at all — the
    folder may have been deleted), INSTALL_ROOT is put first in PYTHONPATH."""

    environment = dict(os.environ if base is None else base)
    previous = environment.get("PYTHONPATH", "")
    environment["PYTHONPATH"] = (
        str(INSTALL_ROOT) + (os.pathsep + previous if previous else "")
    )
    # The child speaks the same interface language (progress, errors).
    from alumenans import i18n

    environment[i18n.ENV_VAR] = i18n.get_language()
    return environment
