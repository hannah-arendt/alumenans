# CLAUDE.md

This file gives guidance to Claude Code (claude.ai/code) for work in this repository.

ALumenans is a desktop app for sociologists. It turns interview recordings into transcripts, and then supports proofreading and the anonymization of personal data. Everything runs locally, on Windows and on macOS.

## Read these first

Before you change code, read both of these documents in full:

- `docs/CONTRIBUTING.md`: setup, the commands, which check to run after which change, the conventions, the dependency checklist and the pull request rules.
- `docs/design.md`: how the app is built, and why. It covers the frontend and the backend, the session and its operations, the interview, language packs, transcription, proofreading, anonymization, storage, security and packaging, and it ends with a glossary.

Read these when the task touches them: `docs/models.md` (the models), `tests/corpus/README.md` (the test corpus), `infra/README.md` (the Windows test machine, the published builds, Terraform).

This file does not repeat those documents. It holds the rules that are for Claude, and details that the documents do not have. The design document says "frontend" where the code says "page".

## Git

- Never commit (or amend, or push) unless the user explicitly asks for it. The user makes the commits; leave changes in the working tree for them to review and commit.
- Propose the title of a pull request together with its description. `docs/CONTRIBUTING.md` has the rules for titles.
- Pull request descriptions are written to `docs/local/PR.md` (gitignored), not only into the chat; the user posts them. Write each paragraph and each list item as one line, with no line breaks inside it: GitHub turns a line break in a description into a visible one.

## Rules for writing code

- **Code minimalism.** Never add a special case when the general case already covers the same behavior. Less code is the direction the codebase is moving in: prefer deleting a rule to keeping it "just in case".
- **Imports are absolute:** `from alumenans.storage.interview_store import …`. Mock targets use the full dotted path of the module that looks the name up: `patch("alumenans.jobs.subprocess.Popen")`.
- **No Russian in new comments and docstrings**, unless the point cannot be made without it (a rule about a specific Russian ending, say). Give examples in English: "Hello," and not «Привет,». Older code quotes Russian examples in comments; that is being phased out, so do not copy it.
- **Nothing is measured, nothing is added.** Do not add a detector, a pattern that matches on the words around the data, or a rule of a policy without a measurement on the corpus.
- **Workflows.** Pin every action to a commit, with its version in a comment (Dependabot updates both), and pass values to scripts through `env`, never as `${{ }}` inside `run`.

Rules for tests:

- A test makes the session state that it needs: `session.enter(Chosen(study, Recording.of([file])))`.
- A test never lets a job start unpatched. Jobs are built by `_transcriber` in `operations/recording.py` and `_downloader` in `operations/study.py`, and tests replace those two functions. An unpatched downloader would start a real download.
- A test that asserts Russian messages pins the language with `i18n.set_language("ru", persist=False)` in `setUpModule`, because the interface follows the system language until a user chooses.
- A test that reads source or HTML finds it through `alumenans.paths.PACKAGE_DIR` or `RESOURCES`, not `__file__`.
- The tests of what a language pack knows are in `tests/languages/<code>/`. A test of shared code that needs a language should make one up (`languages.Language("xx", ...)`), though many still use Russian.

## What the documents do not cover

### The frontend's modules

- The script is ES modules with no build step. `main.js` wires the events and is the only module that runs code when it is loaded; the others only declare. `tests/test_page.py` checks this, and that every import names something exported. A name used from another module must be imported: nothing checks that before the line runs.
- `i18n.js` is a classic script that the frontend loads before its modules, so `tr`, `trn`, `I18N` and `UI_LANG` are globals there. `trn("key", n)` takes plural keys (`.one`, `.few`, `.many`), and the markup also has `data-i18n-title`, `data-i18n-placeholder` and `data-i18n-aria-label`.
- Edits go through `sendEdit`, which applies the interview of a stale reply and returns a reply. Every other call site handles a failure in a `catch` and never reads `ok`.
- The text search runs in the frontend, on the transcript, so that masked words are found too. `search.js` has copies of `bare` and `normalized` from `text.py`. A change to one copy is a change to both; `tests/test_page_logic.py` compares them.
- The frontend names a group and an occurrence by keys (`e5` for an entity, `w3-4` for words, `s2` for a speaker's name), and every reply of an anonymization step carries the anonymization key as `anonymization`. `groups.js` holds the logic of the key that needs no window.

### What the frontend is told

- The view modules in `operations/` build the replies: `session_view.view` for the session, `study_view.listed` for a `Study`, `interview_view.report` for an `Update`. Do not read the dict of a reply to decide something in the backend.
- `view(session)` is the session as the frontend draws it: the state by name, a version number, and what the state holds that is shown outside the study's list and the interview (the folder, the recording, why a study is locked again or a transcription did not end in an interview). Every reply to an operation that moved the session carries it as `session`, and the client hands it to `applySession`.
- The study's title and list, and the interview, are not in the view, and a change to them is not a change of state. The frontend asks for them (`study_view`, `interview_view`) and keeps the last that it was told (`SESSION.study`, `PROOF`). A reply that carries `study` is applied by the client (`applyStudy`); every operation that changes the list returns one.
- Do not put the list into a state, and do not make a transition to the same state in order to tell the frontend something: return it in the reply.
- An interview is opened in one way: `open_interview(id)` with the key of an entry of the list, or `choose_recording` for a file outside the folder. Work that exists opens at once, and a recording without work is chosen for transcription. The frontend fetches the interview with `interview_view` when it sees one open that it does not hold.
- What changes without the frontend asking, it hears from one operation, `progress(heard)` in `operations/application.py`. The reply carries the view again if the session has moved since version `heard`.

### The backend

- **`AppApi`** has one method for each operation and nothing else public: pywebview gives the frontend every public method and walks into every public attribute.
- **`Session.call`** is the only code that reads or replaces the state. The messages for an operation that is refused in a state are in one table, `_why_not`. The server serves the audio of the session that it was given (`Session.recording()`).
- **Jobs.** `Reporter` is the child's side of a job: JSON lines of type `progress`, `error` or `result`. `open_channel` keeps the real standard output private to those lines and points descriptor 1 at standard error, so that the output of a library cannot corrupt a result. A child starts as a module (`jobs.python()`, `jobs.environment()`), with no working directory; running a file inside the package directly would break its imports. A child stops by being terminated, so it must own nothing that a sudden end damages.
- **Transcription.** The stages run one after another on purpose: each already uses several cores, and running recognition and diarization concurrently was measured to save no time. The app's own process imports `transcription/__init__.py` at startup, so that module imports nothing heavy; the other modules of the package import numpy when they load. This is about startup time only: the app's process imports numpy when it first needs it, as the search for personal data does (`anonymization/gliner.py`). For the same reason it imports `transcription/decoding.py` and `document/speech_table.py` inside the functions that use them, and not at the top of a module.
- **Storage.** The stores import `from sqlcipher3 import dbapi2 as sqlite3`: its exceptions are not the standard library's `sqlite3.Error`. A file is made by `create` and opened by `open`, at every level, and `open` never makes a file.
- **Languages.** The interface language follows the operating system until the user chooses, and is English when the system's language is neither Russian nor English. The choice is stored in `.ui-language` and passed to child processes as `ALUMENANS_UI_LANGUAGE`. File names that the app writes are English whatever both languages are, and so is every code stored in a study or interview file. Text addressed to the researcher inside a file that the app writes follows the interface language.

### The study's list

- `OpenStudy.look()` returns a `Study`, whose `entries` are the list: each `Worked` (an interview that has a file), then each `Unstarted` (a media file of the folder that no interview has as its recording), then each `Forgotten` (the line left of a deleted interview). Nothing in the backend keeps a `Study`: an operation that needs an entry looks (`state.study.look().worked(id)`). The lookups of `Study` (`entry`, `worked`, `owner`, `started_from`) raise `StudyError`, whose message the user is shown. An interview file that cannot be read, or is in another language, is not an entry: `look` reports it in `Study.unreadable`.
- Nothing is read out of file names. An interview has a name that the user can change (it starts as the recording's), and the parts of an interrupted interview are joined by the user (`add_part`).
- A recording file is looked for only where the interview remembers it, never by its name. The user says where a missing one is (`find_recording`, which asks first when its length is not that of the transcribed one). A file is the recording of one interview (`Study.owner`), and a recording that an interview already has is transcribed only through `transcribe_again`.
- `delete_interview` really deletes the interview's file, and its recording if asked. If the anonymized text was saved, the study keeps a line under the name of the file that it was saved as.
- `media.py` holds what is about a media file and not about transcription: `SUFFIXES`, `validate`, `duration`.
