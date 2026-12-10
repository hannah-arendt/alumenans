#!/usr/bin/env python3
"""A walk through the page: the real page, in the real window, against the
real application, in a study made for the occasion.

    python tools/walk.py          (or: make walk)

The window stays hidden. A script is run inside the page, where it does what
a person would: it fills in the password dialog, clicks an interview in the
list, edits a turn. Each step prints what it saw and whether that is what
was expected; the exit status is 1 if a step failed.

This is not part of the test suite. It needs a machine that can open a
window, and the models of the Russian pack: opening the study downloads
them if they are missing, as the program would. It is for after a change
to how the page and the application talk, where the suite sees neither
side's mistakes in the other.

Not walked: choosing a recording, transcription, the save dialogs, the
export. They need a recording or a system dialog.
"""

from __future__ import annotations

import json
import logging
import shutil
import sys
import tempfile
import threading
from pathlib import Path

import webview

from alumenans import i18n
from alumenans.api import AppApi
from alumenans.document.transcript import from_machine_turns
from alumenans.operations import study as study_operations
from alumenans.server import SESSION_PARAMETER, SESSION_SECRET, Server, free_port
from alumenans.storage.interview_store import Details, InterviewStore, interview_path_for
from alumenans.transcription.service import TranscriptionManager

PASSWORD = "a long password"

# What every stage starts with: the page's modules, and how to wait, to
# answer the password dialog and to catch what the client throws.
PRELUDE = r"""
const seen = [];
const note = (name, value) => seen.push([name, value]);
const wait = ms => new Promise(done => setTimeout(done, ms));
const until = async (what, test, ms = 15000) => {
  for (let passed = 0; passed < ms; passed += 100){
    if (test()) return;
    await wait(100);
  }
  throw new Error("waited in vain for " + what);
};
const $ = id => document.getElementById(id);
await until("the bridge", () => window.pywebview && typeof window.pywebview.api.study_open === "function");
const session = await import("/page/session.js");
const transcript = await import("/page/transcript.js");
const anonymization = await import("/page/anonymization.js");
const {app} = await import("/page/client.js");
const password = async text => {
  await until("the password dialog", () => $("studyPassword").open);
  $("studyPassFirst").value = $("studyPassAgain").value = text;
  $("studyLanguage").value = "ru";
  $("studyPassOk").click();
};
const thrown = async call => {
  try { await call(); return "nothing"; } catch (error){ return error.kind || error.constructor.name; }
};
"""

# Each stage is the body of an async function in the page; FOLDER and
# PASSWORD are put in as text. Between the two, Python makes an interview
# file in the study: no recording has to be transcribed for it.
NEW_STUDY = r"""
const opening = session.openStudyFolder(FOLDER);
await password(PASSWORD);
await opening;
note("a new study is created and unlocked", [session.STUDY.unlocked, $("transcribeError").textContent]);
"""

THE_REST = r"""
const opening = session.openStudyFolder(FOLDER);
await password("not the password");
await until("the complaint", () => $("studyPassword").open && !$("studyPassError").hidden);
note("a wrong password is asked for again", $("studyPassError").textContent !== "");
await password(PASSWORD);
await opening;
note("the study lists its interview, which has no recording",
     session.STUDY.recordings.map(item => [item.name, item.audio, item.turns]));

$("studyList").querySelector("[data-recording]").click();
await until("proofreading", () => transcript.PROOF.turns.length > 0 && !$("proofreadingView").hidden);
await until("the check", () => !transcript.PROOF.loading);
note("the interview opens in proofreading", [transcript.PROOF.turns.map(turn => turn.text), transcript.PROOF.error]);
note("its turns are drawn", $("proofTurns").querySelectorAll("article").length);

const turn = transcript.PROOF.turns[1];
const edited = await transcript.sendEdit(revision => app.interview_retext(revision, turn.id, "My name is Anna Petrovna."));
note("an edit comes back as the new text", [edited.ok, transcript.PROOF.turns[1].text, transcript.PROOF.revision]);
await transcript.undoProof();
note("undo takes it back", transcript.PROOF.turns[1].text);
await transcript.redoProof();
note("redo makes it again", transcript.PROOF.turns[1].text);

note("an edit of an older revision is stale", await thrown(() => app.interview_merge(0, turn.id)));
const stale = await transcript.sendEdit(() => app.interview_merge(0, turn.id));
note("and through sendEdit it is a reply, with the page up to date", [stale.kind, transcript.PROOF.revision]);
const joined = await transcript.sendEdit(revision => app.interview_merge(revision, turn.id));
note("an edit that does not fit is refused with a message", [joined.ok, joined.error !== ""]);
note("an operation the state does not allow is refused", await thrown(() => app.start_transcription(2)));
note("a call that does not fit the operation fails", await thrown(() => app.interview_merge("x")));
note("an operation that does not exist is an error", await thrown(() => app.no_such_operation()));

note("the study remembers a word", (await app.study_add_word("gizmo")).words);

await anonymization.openAnonymizer();
await until("the search for personal data",
            () => !anonymization.ANON.scanning && (anonymization.ANON.view || anonymization.ANON.error), 120000);
note("the anonymization tab shows the search", [anonymization.ANON.error, Array.isArray(anonymization.ANON.view.suggestions)]);
note("(what the search suggested)", anonymization.ANON.view.suggestions.map(item => [item.category, item.pseudonym]));

await session.openStudyFolder(FOLDER + "-absent");
note("a folder that is not there is said so", $("transcribeError").textContent !== "");
"""

EXPECTED = {
    "a new study is created and unlocked": [True, ""],
    "a wrong password is asked for again": True,
    "the study lists its interview, which has no recording": [["Interview_01.m4a", False, 2]],
    "the interview opens in proofreading": [["What is your name ?", "My name is Anna."], ""],
    "its turns are drawn": 2,
    "an edit comes back as the new text": [True, "My name is Anna Petrovna.", 1],
    "undo takes it back": "My name is Anna.",
    "redo makes it again": "My name is Anna Petrovna.",
    "an edit of an older revision is stale": "stale",
    "and through sendEdit it is a reply, with the page up to date": ["stale", 3],
    "an edit that does not fit is refused with a message": [False, True],
    "an operation the state does not allow is refused": "refused",
    "a call that does not fit the operation fails": "failed",
    "an operation that does not exist is an error": "Error",
    "the study remembers a word": ["gizmo"],
    "the anonymization tab shows the search": ["", True],
    "a folder that is not there is said so": True,
}


def shown(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def make_interview(study) -> None:
    """An interview of two turns, as a transcription would have left it."""

    def turn(speaker, start, text):
        words = [
            {"text": word, "start": start + index, "end": start + index + 0.5}
            for index, word in enumerate(text.split())
        ]
        return {"speaker": speaker, "words": words}

    store = InterviewStore(interview_path_for("Interview_01.m4a", study.folder), study.secret)
    try:
        store.create(
            from_machine_turns([turn(1, 0.0, "What is your name ?"), turn(2, 10.0, "My name is Anna.")]),
            Details(recording="Interview_01.m4a", duration=20.0, language=study.language.code),
        )
    finally:
        store.close()


def walk(window, api, folder: Path, failures: list[str]) -> None:
    def stage(body: str) -> None:
        """Runs a stage in the page and reports what it noted."""

        script = (
            "(async () => {" + PRELUDE + "try {" + body + "} catch (error){"
            ' note("THE STAGE STOPPED", String(error && (error.stack || error))); }'
            " return JSON.stringify(seen); })()"
        )
        script = script.replace("FOLDER", json.dumps(str(folder))).replace("PASSWORD", json.dumps(PASSWORD))
        answered = threading.Event()
        results = []
        window.evaluate_js(script, lambda result: (results.append(result), answered.set()))
        if not answered.wait(240):
            failures.append("a stage did not finish")
            return
        for name, value in json.loads(results[0]):
            if name not in EXPECTED and not name.startswith("("):
                failures.append(name)
                print(f"FAILED  {name}: {value}")
            elif name in EXPECTED and value != EXPECTED[name]:
                failures.append(name)
                print(f"FAILED  {name}: {shown(value)}, expected {shown(EXPECTED[name])}")
            else:
                print(f"ok      {name}" + (f": {shown(value)}" if name.startswith("(") else ""))
            reported.add(name)

    reported: set[str] = set()
    try:
        window.events.loaded.wait()
        stage(NEW_STUDY)
        if not failures:
            make_interview(api._session.state.study)
            stage(THE_REST)
        for name in EXPECTED:
            if name not in reported:
                failures.append(name)
                print(f"FAILED  {name}: the walk did not get there")
    finally:
        window.destroy()


class Kept(logging.Handler):
    """Keeps what is logged. The walk makes the application refuse and fail
    on purpose, so the log is worth reading only when a step went wrong."""

    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


def main() -> int:
    log = Kept()
    logging.basicConfig(level=logging.INFO, handlers=[log])
    i18n.set_language("en", persist=False)
    home = Path(tempfile.mkdtemp(prefix="alumenans-walk-"))
    folder = home / "study"
    folder.mkdir()
    # Opening a study remembers its folder; never in the real install folder.
    study_operations.LAST_FOLDER = home / ".last-folder"
    transcriber = TranscriptionManager()
    api = AppApi(transcriber)
    server = Server(free_port(), api._session)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    failures: list[str] = []
    try:
        window = webview.create_window(
            "ALumenans",
            f"http://127.0.0.1:{server.server_port}/?lang=en&{SESSION_PARAMETER}={SESSION_SECRET}",
            js_api=api,
            hidden=True,
        )
        # The shell has no window: nothing here opens a dialog, and the page
        # saying it is ready must not show this one.
        webview.start(walk, (window, api, folder, failures))
    finally:
        api._session.close()
        transcriber.shutdown()
        server.shutdown()
        server.server_close()
        shutil.rmtree(home, ignore_errors=True)
    if failures:
        print("\nThe log of the walk:\n" + "\n".join(log.lines))
    print("the walk failed" if failures else "the walk passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
