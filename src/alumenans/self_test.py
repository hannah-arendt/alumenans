#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`python -m alumenans --self-test`: prove that a build works, without a window.

CI runs this on the installed Windows program and on the unpacked macOS
app; developers can run it in a checkout (`make self-test`). It needs no
network and downloads no models. What it does check is everything that
has broken on people's machines before:

* every bundled package really imports (a missing DLL or a wrong-arch
  `.so` only shows up on import, not in `find_spec`);
* on Windows, the libraries of the Visual C++ runtime that the packages
  loaded come from the build and not from the machine;
* the shipped resources are where the app looks for them;
* every language pack does its work without downloads (for Russian:
  Natasha, pymorphy3) on a text of its language;
* the local HTTP server serves the screen;
* a child process (`-m alumenans.transcription.worker`) starts with the
  same interpreter and sees the same packages;
* the bundled ffmpeg runs (on the Mac this proves the exec bit survived
  the zip);
* the study files really are encrypted on disk, WAL included, and open
  again only with the right password (SQLCipher is a native extension).

Each check prints one `ok` / `FAIL` line; the exit code is the number of
failures, capped at 1.
"""

from __future__ import annotations

import ast
import importlib
import json
import re
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

# This module imports nothing but the standard library when it loads, so
# that the build scripts can call `required_modules`.

# The modules through which pywebview reaches the window on each platform:
# pyobjc on the Mac, where the window is a WKWebView, and pythonnet (the
# module `clr`) on Windows, where it is a WebView2. pywebview imports them
# and the package does not, so they are named here.
WINDOW_MODULES = {"darwin": ("objc", "WebKit"), "win32": ("clr",)}

# The libraries of Microsoft's Visual C++ runtime, by the names under which
# Windows loads them.
CPP_RUNTIME = (
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "vcruntime140_threads.dll",
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "msvcp140_atomic_wait.dll",
    "msvcp140_codecvt_ids.dll",
    "concrt140.dll",
    "vcomp140.dll",
)

# What must not be readable in an encrypted file.
SAMPLE = "the title of the self-test study"


def third_party_imports() -> dict[str, set[str]]:
    """Returns every third-party module that the package imports, by its
    top-level name, with the files of the package that import it.

    The modules are read from the source code and are not imported, so
    this works where they are not installed."""

    from alumenans.paths import PACKAGE_DIR

    found: dict[str, set[str]] = {}
    for path in PACKAGE_DIR.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            for name in names:
                top = name.split(".")[0]
                if top == "alumenans" or top in sys.stdlib_module_names:
                    continue
                found.setdefault(top, set()).add(path.relative_to(PACKAGE_DIR).as_posix())
    return found


def required_modules(platform: str = sys.platform) -> tuple[str, ...]:
    """Returns the third-party modules that a build for the platform must
    contain: every module that the package imports, and those that
    pywebview needs on that platform.

    The app imports most of them only when it first needs them, so a build
    in which one of them does not load would still open its window. The
    builds and the self-test therefore check each one."""

    return tuple(sorted(third_party_imports())) + WINDOW_MODULES.get(platform, ())


def _check_imports() -> str:
    for module in required_modules():
        importlib.import_module(module)
    # The app itself, with everything it imports when it starts: the
    # self-test does not go through it.
    importlib.import_module("alumenans.app")
    return f"{len(required_modules())} modules and the app"


def _check_cpp_runtime() -> str:
    """Checks, on Windows, that every library of the Visual C++ runtime that
    the packages loaded lies in the Python installation.

    A native package that needs such a library and does not find it in the
    build takes the copy that Windows has. A machine on which the Visual C++
    Redistributable is installed hides that the build is incomplete, and a
    machine without it cannot load the package. A checkout on Windows fails
    this check for the same reason: it runs on the libraries of the
    developer's machine."""

    if sys.platform != "win32":
        return "only on Windows"
    import ctypes
    from ctypes import wintypes

    for module in required_modules():
        importlib.import_module(module)
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetModuleHandleW.restype = wintypes.HMODULE
    kernel.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
    installation = Path(sys.base_prefix).resolve()
    loaded = []
    for name in CPP_RUNTIME:
        handle = kernel.GetModuleHandleW(name)
        if not handle:
            continue
        buffer = ctypes.create_unicode_buffer(32768)
        kernel.GetModuleFileNameW(handle, buffer, len(buffer))
        library = Path(buffer.value).resolve()
        if installation not in library.parents:
            raise AssertionError(f"{library} was loaded from outside {installation}: the build does not contain it")
        loaded.append(name)
    return ", ".join(loaded)


def _check_resources() -> str:
    from alumenans.paths import RESOURCES

    for name in ("page/index.html", "page/main.js", "page/i18n.js", "ALumenans_logo.ico"):
        if not (RESOURCES / name).is_file():
            raise AssertionError(f"missing {RESOURCES / name}")
    return str(RESOURCES)


def _check_languages() -> str:
    """Every language pack does its work on a text of its own language:
    the detectors that need no download, the dictionary and the forms."""

    from alumenans import languages
    from alumenans.anonymization.findings import claims
    from alumenans.document.transcript import from_machine_turns
    from alumenans.lexicon import study_lexicon
    from alumenans.proofreading import check

    for code in languages.codes():
        language = languages.get(code)
        # The pack's own words: its default pseudonyms, brackets aside.
        words = " ".join(language.default_pseudonyms.values()).replace("[", "").replace("]", "").split()
        heard = from_machine_turns(
            [{"speaker": 1, "words": [
                {"text": text, "start": place, "end": place + 1.0, "confidence": 0.99}
                for place, text in enumerate(words)
            ]}]
        )
        claims(heard, [detector for detector in language.detectors if not detector.models])
        flagged = check(heard, study_lexicon(language))
        if flagged:
            raise AssertionError(f"{code}: proofreading flagged the pack's own words: {flagged!r}")
        if language.in_form_of:
            language.in_form_of(words[0], " ".join(words), 0, len(words[0]))
    return ", ".join(languages.codes())


def _check_http() -> str:
    from alumenans.session import Session

    from alumenans import server as http

    server = http.Server(Session())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    # Never go through a proxy for loopback, whatever the environment says.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with opener.open(base + "/", timeout=30) as response:
            screen = response.read()
        if b"<html" not in screen.lower():
            raise AssertionError("GET / did not return the screen")
        # The screen's text lives in a separate script; without it every label is a bare key.
        with opener.open(base + "/page/i18n.js", timeout=30) as response:
            if b"const I18N" not in response.read():
                raise AssertionError("GET /page/i18n.js did not return the interface catalog")
        # The page's script is modules: one that is missing, or is not served
        # as a script, leaves a window in which nothing answers.
        with opener.open(base + "/page/main.js", timeout=30) as response:
            modules = re.findall(r'from "\./([\w.]+)"', response.read().decode("utf-8"))
        if not modules:
            raise AssertionError("GET /page/main.js imports nothing")
        for name in modules:
            with opener.open(f"{base}/page/{name}", timeout=30) as response:
                if not response.headers["Content-Type"].startswith("text/javascript"):
                    raise AssertionError(f"GET /page/{name} is not served as a script")
        # The recording is given only with the launch's secret: 403 without
        # it, and with it 404 here, where no recording is chosen.
        for headers, expected in (({}, 403), ({http.SESSION_HEADER: http.SESSION_SECRET}, 404)):
            try:
                opener.open(urllib.request.Request(base + "/audio", headers=headers), timeout=30).close()
            except urllib.error.HTTPError as error:
                if error.code != expected:
                    raise
            else:
                raise AssertionError("GET /audio answered with no recording chosen")
    finally:
        server.shutdown()
        server.server_close()
    return f"{len(screen)} bytes of UI"


def _check_worker_process() -> str:
    from alumenans import jobs, languages

    answer = subprocess.run(
        [str(jobs.python()), "-m", "alumenans.transcription.worker", "--language", languages.codes()[0], "check"],
        env=jobs.environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        creationflags=jobs.CREATE_NO_WINDOW,
    )
    # `check` exits 1 when the models are not downloaded yet; that is
    # expected here. What matters is that the child started and answered.
    lines = [line for line in answer.stdout.splitlines() if line.startswith("{")]
    events = [json.loads(line) for line in lines]
    if answer.returncode not in (0, 1) or not any(e.get("type") == "check" for e in events):
        raise AssertionError(
            f"worker exited {answer.returncode}: {(answer.stderr or answer.stdout)[-600:]}"
        )
    ready = next(e for e in events if e.get("type") == "check")["ready"]
    return f"{jobs.python()} (models {'ready' if ready else 'not downloaded'})"


def _check_ffmpeg() -> str:
    import imageio_ffmpeg

    from alumenans import jobs

    executable = imageio_ffmpeg.get_ffmpeg_exe()
    answer = subprocess.run(
        [executable, "-version"],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=60,
        creationflags=jobs.CREATE_NO_WINDOW,
    )
    if answer.returncode != 0:
        raise AssertionError(f"{executable} -version exited {answer.returncode}")
    return answer.stdout.splitlines()[0] if answer.stdout else executable


def _check_encrypted_storage() -> str:
    import tempfile
    from contextlib import closing
    from pathlib import Path

    from alumenans import languages
    from alumenans.storage import cipher
    from alumenans.storage.cipher import StudySecret
    from alumenans.storage.study_store import STUDY_FILE_NAME, StudyStore

    with tempfile.TemporaryDirectory(prefix="alumenans-self-test-") as folder:
        path = Path(folder) / STUDY_FILE_NAME
        secret = StudySecret.create("self-test password")
        store = StudyStore.create(path, secret, languages.codes()[0])
        try:
            store.set_title(SAMPLE)
            # Read while still open: the newest pages are in the WAL then.
            for item in (path, path.with_name(path.name + "-wal")):
                if item.is_file() and SAMPLE.encode("utf-8") in item.read_bytes():
                    raise AssertionError(f"plaintext found in {item.name}")
            if path.read_bytes()[:16] != secret.salt:
                raise AssertionError("the file does not start with the study salt")
        finally:
            store.close()
        again = StudyStore.open(path, StudySecret.for_file(path, "self-test password"))
        try:
            title = again.title()
        finally:
            again.close()
        if title != SAMPLE:
            raise AssertionError("the encrypted study did not read back")
        try:
            cipher.open(path, StudySecret.for_file(path, "wrong password")).close()
        except cipher.WrongPassword:
            pass
        else:
            raise AssertionError("a wrong password opened the study")
        with closing(cipher.open(path, secret)) as connection:
            details = cipher.cipher_details(connection)
    return f"SQLCipher {details['version']}, {details['provider_version']}"


CHECKS: list[tuple[str, Callable[[], str]]] = [
    ("bundled packages import", _check_imports),
    ("Visual C++ runtime in the build", _check_cpp_runtime),
    ("resources present", _check_resources),
    ("language packs (no downloads)", _check_languages),
    ("local HTTP server", _check_http),
    ("worker child process", _check_worker_process),
    ("bundled ffmpeg", _check_ffmpeg),
    ("encrypted study files", _check_encrypted_storage),
]


def run() -> int:
    from alumenans import __version__
    from alumenans.paths import PACKAGE_DIR, data_dir

    # The report names folders under the user's profile, which a console
    # or a file in the system's own encoding may not be able to show.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(f"ALumenans {__version__} self-test")
    print(f"python: {sys.executable} ({sys.version.split()[0]}, {sys.platform})")
    print(f"package: {PACKAGE_DIR}")
    print(f"data folder: {data_dir()}")
    failures = 0
    for name, check in CHECKS:
        started = time.monotonic()
        try:
            detail = check()
        except Exception:
            failures += 1
            print(f"FAIL  {name}")
            print("      " + traceback.format_exc().strip().replace("\n", "\n      "))
            continue
        print(f"ok    {name} [{time.monotonic() - started:.1f}s] {detail}")
    print("self-test " + ("passed" if not failures else f"FAILED ({failures} check(s))"))
    sys.stdout.flush()
    return 1 if failures else 0
