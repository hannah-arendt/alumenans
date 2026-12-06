# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Git

- Never commit (or amend, or push) unless the user explicitly asks for it. The user makes the commits; leave changes in the working tree for them to review and commit.
- Pull request titles start with a type and a colon, then a capitalized summary: `feat:` (new behaviour for the person using the app), `fix:`, `refactor:` (same behaviour, different code), `chore:`, `ci:`, `docs:`, `test:`. Examples on `main`: `chore: Add CODEOWNERS`, `ci: Set artifact retention to 1 day`. When a pull request mixes types, use the one that describes what a user of the app would notice, so `feat:` before `fix:` before the rest. Propose the title together with the description.
- Pull request descriptions are written to `docs/local/PR.md` (gitignored), not only into the chat; the user posts them. Write each paragraph and each list item as one line, with no line breaks inside it: GitHub turns a line break in a description into a visible one.

## What this is

ALumenans is a desktop app for sociologists that turns Russian-language interview recordings into transcripts, then supports proofreading and anonymization of personal data. Everything runs locally and offline after first launch. The only network use is the first-run download of models. All Python packages ship inside the builds; the app never runs pip. The app runs on Windows (Inno Setup installer with bundled Python) and macOS (an app bundle that is also built on Windows).

Layout: the `alumenans` package is in `src/alumenans/`, with `tests/` and `tools/` at the repo root. `packaging/windows/` holds the Windows installer, `packaging/windows/dev/` the `.bat` launchers for running from a checkout, and `packaging/macos/` the macOS build. Dependencies and metadata are in `pyproject.toml`.

## Commands

```bash
pip install -e .[dev]                                             # or: export PYTHONPATH=src
python -m unittest discover -s tests                              # full suite (~610 tests, about a minute)
pytest                                                            # same suite; pyproject sets pythonpath=src
python -m unittest tests.test_proofreading                        # one module
python -m unittest tests.test_proofreading.PolicyTests.test_an_unknown_word_is_flagged_however_sure_the_model_was  # one test
python -m alumenans                                               # launch the app (downloads models on first run)
python -m alumenans.transcription.worker transcribe rec.m4a --output result.json --speakers 2   # transcription without the UI
python tools/evaluate.py --reference .golden/<ref> --result result.json            # word error rate (WER) / speaker / anonymization metrics
python tools/startup_check.py                                     # startup diagnostics
python -m alumenans --self-test                                   # headless check that a build works (no window, no models)
python tools/version.py set 0.4.0                                  # set the version in .iss, pyproject.toml and __init__.py (or: make set-version V=0.4.0)
```

The root `Makefile` wraps these with uv and `.venv`: `make install` (or `make install-cpu` for CPU-only torch), `make test`, `make test T=tests.test_proofreading`, `make run`, `make self-test`; `make corpus A="run"` (the pipeline on the recordings under `tests/corpus/`, stage by stage; `tests/corpus/README.md`); `make help` lists all targets. On Linux, `make run` also needs `make linux-gui` (the optional `linux-gui` extra: Qt for pywebview's window; Linux is a dev platform only, not shipped).

Tests are written with `unittest`; pytest runs them as well. Some tests fail with `ModuleNotFoundError` unless the heavy runtime packages are installed (`natasha`, `pymorphy3`, `numpy`, …). `pip install -e .` installs them. The exact pins live only in `pyproject.toml`.

Builds:
- Windows: `packaging/windows/build-installer.ps1`. It needs Inno Setup 6 (found via `$env:ISCC`, PATH, Program Files or LOCALAPPDATA) and a Python runtime in `packaging/windows/python-runtime/`, which `python packaging/windows/fetch-runtime.py` downloads from python-build-standalone. It pip-installs the `pyproject.toml` dependencies (via `packaging/dependencies.py`) into that runtime and import-checks them before compiling. The version comes from `packaging/windows/ALumenans.iss` (`#define AppVersion`) and must match `pyproject.toml` and `alumenans/__init__.py`; `test_packaging.py` checks this.
- macOS: `packaging/macos/build-mac.py`. It runs on Windows, downloads python-build-standalone into `packaging/macos/runtime-cache/`, and cross-installs the dependencies for `aarch64-apple-darwin` / macOS 14 with **uv**, which must be on PATH. uv is used instead of `pip --platform` because pip would evaluate `sys_platform` markers for the host and drop pyobjc. `check_packages` rejects any non-Mach-O native code, i.e. a C extension that got built from source on the host.
- Both builds copy the whole `src/alumenans` tree and start the app with `python -m alumenans`. There is no per-file list to maintain.

CI (`.github/workflows/ci.yml`, on every PR and push to `main`) only calls the reusable `.github/workflows/build.yml`, which holds the jobs:
- Linux: the test suite plus `make self-test`.
- Windows: builds the installer, installs it silently, checks the Start-menu shortcut, then runs `--self-test` with the installed `python.exe` and `pythonw.exe`.
- macOS: the app is built on a Windows runner, as in real life, then unpacked with `ditto` on macos-15, the oldest Apple Silicon runner GitHub hosts (the app's minimum, macOS 14, is no longer available as arm64), where `Contents/MacOS/ALumenans --self-test` is run through the real launcher.

Releases (`.github/workflows/release.yml`) are started by hand from the Actions tab and never bumped in PRs:
- The version is picked by `tools/version.py next`: the code's version if it is newer than every release and tag (so setting e.g. 1.0.0 by hand is respected), otherwise the newest release with the minor number raised.
- It runs `build.yml` with that version, so the release is built and tested by the same jobs as CI, then commits the version on top of the released commit and pushes only the tag `vX.Y.Z`. `main` keeps its old version number; that is expected.
- The installers and `SHA256SUMS.txt` are attached to the release, which is a draft by default.

`src/alumenans/self_test.py` holds the checks. Add one when a new kind of breakage shows up only in installed builds.

## Architecture

**Shell (`app.py`, `launch.py`, `server.py`, `api.py`).** `app.main()` starts a `ThreadingHTTPServer` on 127.0.0.1 and a pywebview window that shows `resources/app.html`. `launch.py` prepares the start (build check, model download, setup window), `server.py` holds the HTTP `Handler`, `api.py` holds `AppApi`, and `current_audio.py` holds the open recording that both of them use. The single-file HTML holds the whole UI: transcription, proofreading and anonymization tabs. The UI reaches Python in two ways:
- **HTTP endpoints on `Handler`**: `/known-words`, `/warmup`, `/health`, plus the UI catalog script `/i18n.js` and audio serving with byte ranges.
- **`AppApi`, exposed as `window.pywebview.api`**, for everything else: picking media, transcription jobs, the open interview (its transcript and every edit to it, the proofreading checks, the search for personal data and every decision about it), study files, and saving the anonymized text or the encrypted key archive.

A separate setup-window process shows progress while `prepare_launch()` downloads models. It closes when the UI calls `mark_interface_ready`. If a module listed in `dependencies.py` is missing, launch stops with an "incomplete build" message (`is_incomplete_build()` recognizes it in either UI language). Nothing is installed at runtime.

**Paths (`paths.py`).** `RESOURCES` holds the read-only files that ship with the package. `INSTALL_ROOT` is the folder that contains the package: `{app}` when installed, `src/` in a checkout, or `ALUMENANS_HOME` if that is set. The app keeps its state there (`.installed`, `.startup.log`, `.last-folder`, `.researcher`, `.ui-language`; `paths.state_file()` renames the pre-0.3.0 Russian-named files on first read), plus `models/` when the folder is writable; otherwise `models_home()` falls back to a per-user folder. Child processes start as modules (`-m alumenans`, `-m alumenans.transcription.worker`) with `child_environment()`, which puts `INSTALL_ROOT` on `PYTHONPATH`. Running a file inside the package directly would break its imports.

**Transcription runs in its own process (`transcription/`).** `service.TranscriptionManager` spawns `worker`, which uses onnx-asr and sherpa-onnx for automatic speech recognition (ASR) and diarization. The worker reports progress as JSON lines on stdout, and sends the finished transcript as one `result` message on the same channel, so no plaintext copy is left on disk (`--output` still writes a file for command-line use). `open_protocol_channel` keeps the real stdout private to the protocol and points descriptor 1 at stderr, which the manager reads separately, so library output can't corrupt the result. A separate process keeps memory free before the anonymization models (GLiNER, Natasha) load. `core.py` holds the pure, model-free logic (chunking, gluing the chunks' words where they overlap, validation, turn boundaries), and most transcription tests target it. `decoding.py` turns the speech model's table (the probability of each piece of text at each 40 ms of audio) into words, each with a confidence and its alternatives: the other wordings the model considered. It reaches the table through private parts of onnx-asr, so check it when that package is bumped.

**The interview value (`document/`).** `transcript.py` and `editing.py` hold the transcript: turns of words, and the edits that make a new transcript from an old one. `interview.py` holds the `Interview`: the transcript plus what the person decided about it (mentions of entities with a category and a pseudonym, dismissals of findings, topic marks, speakers' real names). It is immutable; every action returns a new one, and decisions follow the words through edits. `open_interview.py` keeps the open one, saves each change and holds the single undo history. `rendering.py` computes the anonymized text, the export and the key from it. `docs/local/ANNOTATIONS.md` has the design.

**Proofreading support (`lexicon.py`, `proofreading.py`).** The transcript is the speech model's text as it wrote it; nothing rewrites it. `lexicon.py` holds everything the program takes to be a word: the dictionary (pymorphy3), the filler sounds, and the study's vocabularies (the words the person asked to remember, lists added to the study, and the shipped `resources/names-and-organizations.txt`). It answers one question: is this a word, in any of its forms. In `proofreading.py`, sources look at one turn and return `Evidence` (a span, a source, a score): the speech model's doubt about a word, and a word that is not in the lexicon. One function, `flags`, is the policy: it holds every threshold, makes at most one flag on a span, and suggests another wording only when the model had one made of lexicon words. `check` runs both on a transcript. Flags are computed, never stored; a dismissed one is a dismissal in the interview. `docs/local/PROOFREADING-CHECKS.md` has the design and the numbers behind the thresholds; `python tools/corpus.py flags` measures the flags against the reference transcripts.

**Finding personal data (`detection/`, entry point `detection.findings.detect`).** Findings are hints computed from the transcript, turn by turn, and never stored. The sources: the curated dictionary `resources/names-and-organizations.txt`, GLiNER, Natasha named-entity recognition (NER), vocative detection (`vocative.py`), regex rules (`patterns.py`), and place classification (`places.py`). False positives such as speech fillers, capitalized verbs and the study's subject terms are filtered out, and overlaps are resolved once. `findings.open_findings` lays the findings over the person's decisions; `suggestions.py` groups the open ones (`entities.py`) and proposes an entity and a pseudonym. Inside the package: `curated.py` (public names), `morphology.py` (grammar and inflection of pseudonyms), `models.py` (loading Natasha NER and GLiNER, `MODEL_STATE`), `subject.py` (the study's subject terms), `filters.py` (false positives), `spans.py` (the model sources).

**Persistence (`storage/`, SQLite encrypted with SQLCipher via `sqlcipher3`):**
- `cipher.py`: one study password opens every file of a study. It is stretched once per unlock (PBKDF2) into a raw key; each file is opened with that key plus the study salt, which SQLCipher keeps as the file's first 16 bytes. All pages, the WAL included, are encrypted. The stores import `from sqlcipher3 import dbapi2 as sqlite3`: its exceptions are not stdlib `sqlite3.Error`. Nothing touches a store until a study folder is chosen and unlocked (`AppApi._study_gate`), and nothing is written next to the audio.
- `interview_store.py`: one file per interview, kept in the *study* folder rather than next to the audio, so it survives deletion of the recording. It holds the transcript as transcription returned it (never changed), the interview as it stands now (the transcript and the person's decisions), the interview's guide and notes, and the encrypted key archive. A file made by another version of the program is refused; there is no conversion.
- `study_store.py`: data shared across a series of interviews: the guide, study documents (a vocabulary is one kind of them), the words the person asked to remember, and the explicit "do not anonymize" list. The app may *suggest* entries for this list but must never add them silently.
- `exchange.py`: a file-based boundary with the shared environment. A study file comes in and anonymized exports go out. It must never make network calls.
- `secret_zip.py`: an AES-256 WinZip-compatible zip for the anonymization key, built with stdlib only.

**Guide (`guide/`):** `parse.py` turns the interview guide into structured questions and branches, `align.py` matches the transcript against it, and `speakers.py` uses it to tell the interviewer from the respondent. The parsing does not trust question numbers, separates read-aloud text from interviewer prompts, and skips branches that were not taken.

## Conventions and gotchas

- **Code minimalism.** Never add a special case when the general case already covers the same behaviour. Less code is the direction the codebase is moving in: prefer deleting a rule to keeping it "just in case".

- **Recording language and UI language are independent.** Recordings are Russian only; the UI is Russian or English, chosen by the user (switch in the top bar, stored in `.ui-language`, passed to child processes as `ALUMENANS_UI_LANGUAGE`). In new code, never tie language-data assumptions (ASR model, NER, morphology, word lists, regexes) to the UI language or its strings, or the reverse. What is written into the user's documents follows the recording language: pseudonyms («Персона 1»), speaker labels («Спикер 2») and exported file names stay Russian whatever the UI language. What is addressed to the researcher inside such a file, like the warning and the column names in the key file, is UI text and follows the UI language.

- **UI text goes through a catalog, never a literal.** Python: `t("key", **params)` from `alumenans.i18n`, with the strings in `src/alumenans/locales/ru.py` and `en.py`. The screen: `tr("key", {params})` and `trn("key", n)` (plural `.one`/`.few`/`.many` keys) in JS, and `data-i18n="key"` / `data-i18n-title` / `data-i18n-placeholder` / `data-i18n-aria-label` in the markup, with the strings in `const I18N` in `resources/i18n.js` (loaded by `app.html` before its own script and served by `Handler` at `/i18n.js`). Add every new key to all languages: `tests/test_i18n.py` checks that the keys and placeholders match and that every key used exists. Tests that assert Russian messages pin the language with `i18n.set_language("ru", persist=False)` in `setUpModule`, because CI has no `.installed` and falls back to the system locale.

- **Language rule: English for everything except user-facing text.** File and folder names, identifiers, comments, docstrings, and developer-facing output (build scripts, test messages, `tools/startup_check.py`, the startup log) are English.
  - Russian stays only where an end user reads it: the `ru` UI catalogs (`locales/ru.py`, `I18N.ru` in `resources/i18n.js`), mac launcher dialogs, installer texts, `first-run.txt`, `python-setup.html`, `HOW-TO-RUN.txt`, and exported file names. Their English counterparts are `locales/en.py`, `I18N.en`, `first-run.en.txt` and `HOW-TO-RUN.en.txt`.
  - Russian *language data* the app processes also stays: GLiNER label prompts, word lists, regexes, the names dictionary, and Russian sample text in tests.
  - In new code, comments and docstrings contain no Russian words unless the point cannot be made without them (a rule about a specific Russian ending, say). Give examples in English: "Hello," and not «Привет,». Older code quotes Russian examples in comments throughout; that is being phased out, so don't copy it.
- Imports are absolute: `from alumenans.storage.interview_store import …`. Mock targets use the full dotted path of the module that looks the name up: `patch("alumenans.launch.subprocess.run")`.
- **New third-party import → add an exact pin to `pyproject.toml`.** If the app can't start without it, also add it to `REQUIRED_MODULES` in `src/alumenans/dependencies.py`. `tests/test_packaging.py` fails if an import or a required module isn't declared in pyproject. If torch is bumped, check which macOS its wheels need (`MACOS_MIN` in the Mac builder; `LSMinimumSystemVersion` in `Info.plist` must match).
- Tests that read source or HTML use `alumenans.paths.PACKAGE_DIR` / `RESOURCES`, not `__file__`.
- `tests/test_ui_contract.py` asserts exact JS snippets in `app.html`, and wording through the page plus its catalog script (`UI` there, or `screen_catalogs()["ru"]`). Renaming UI strings, keys or handlers breaks it on purpose, so update both together.
- The app runs under `pythonw` with no console, so `sys.stdout` and `sys.stderr` are replaced with devnull. Don't rely on prints for diagnostics. Startup failures go to `startup_stack.txt` in `INSTALL_ROOT` (see `startup_stack.py`).
- In Windows `.bat` files, keep the commands themselves ASCII-only, because cmd breaks on Cyrillic labels and variable names.
- **Licensing.** The app is GPL-3.0-or-later (`LICENSE`). Both builds run `packaging/third_party_licenses.py` on the packages they ship, and it fails if a distribution has no license file. For such a package, add its upstream text to `packaging/license-texts/` and to `OVERRIDES`. When a dependency is added or removed, update `THIRD-PARTY-NOTICES.md`; `tests/test_licenses.py` checks that every direct dependency is listed there.
- Prefer the standard library for new functionality. Every dependency adds to the installer size and has to have macOS arm64 wheels.
