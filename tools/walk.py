#!/usr/bin/env python3
"""A walk through the page: the real page, in the real window, against the
real application, in a study made for the occasion.

    python tools/walk.py          (or: make walk)

The window stays hidden. A script is run inside the page, where it does what
a person would: it fills in the password dialog, clicks an interview in the
list, edits a turn. Each step prints what it saw and whether that is what
was expected; the exit status is 1 if a step failed.

This is not part of the test suite. It needs a machine that can open a
window, and the models of the Russian pack, which it downloads first if
they are missing. It is for after a change to how the page and the
application talk, where the suite sees neither side's mistakes in the
other.

Recordings are transcribed by a stand-in for the worker, which answers at
once: the walk is of the page and the application, not of the models. The
first time the study is opened, a stand-in for the downloader runs as
well, so that the page shows a download.

Not walked: the dialogs of the system (choosing a file, saying where a
recording was moved to, saving the anonymized text).
"""

from __future__ import annotations

import json
import logging
import shutil
import sys
import tempfile
import threading
import wave
from pathlib import Path

import webview

from alumenans import i18n, languages, models
from alumenans.api import AppApi
from alumenans.document.transcript import from_machine_turns
from alumenans.jobs import Job
from alumenans.operations import recording as recording_operations
from alumenans.operations import study as study_operations
from alumenans.server import SESSION_PARAMETER, SESSION_SECRET, Server
from alumenans.storage.interview_store import Details, InterviewStore
from alumenans.study.open_study import OpenStudy
from alumenans.study.study import interview_path_for
from alumenans.window import Window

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
const exporting = await import("/page/export.js");
const {app} = await import("/page/client.js");
const player = await import("/page/player.js");
const turns = await import("/page/turn.js");
const searching = await import("/page/search.js");
const language = await import("/page/language.js");
const password = async text => {
  await until("the password dialog", () => $("studyPassword").open);
  $("studyPassFirst").value = $("studyPassAgain").value = text;
  $("studyLanguage").value = "ru";
  $("studyPassOk").click();
};
const state = () => session.SESSION.view.state;
const thrown = async call => {
  try { await call(); return "nothing"; } catch (error){ return error.kind || error.constructor.name; }
};
"""

# Each stage is the body of an async function in the page; FOLDER and
# PASSWORD are put in as text. After the first, Python makes an interview
# file in the study, of a recording that is not there, and makes the next
# look at the study's folder fail.
NEW_STUDY = r"""
const opening = session.openStudyFolder(FOLDER);
await password(PASSWORD);
const download = $("downloadProgress");
await until("the download", () => state() === "preparing" && !download.hidden
  && download.querySelector(".progress-message").textContent !== "");
note("while models are downloaded, the welcome screen shows the download in place of the ways into a study",
     [$("studyWelcomeWays").hidden, download.querySelector(".progress-message").textContent,
      download.querySelector(".progress-fill").style.width, !!download.querySelector(".job-stop")]);
await opening;
await until("the study", () => state() === "unlocked" && session.SESSION.study);
note("a new study is created and unlocked", [state(), $("transcribeError").textContent]);
"""

WITHOUT_A_LIST = r"""
const opening = session.openStudyFolder(FOLDER);
await password(PASSWORD);
await opening;
await until("the complaint", () => state() === "unlocked" && $("welcomeError").textContent !== "");
note("if the study's list cannot be read, the welcome screen says why and offers another folder",
     [$("studyWelcome").hidden, $("studyHome").hidden, $("welcomeError").textContent, $("studyWelcomeWays").hidden]);
$("tabStudy").click();
await until("the list", () => session.SESSION.study);
note("the list is shown once it can be read, and the complaint is gone",
     [$("studyWelcome").hidden, $("studyHome").hidden, $("transcribeError").textContent]);
"""

THE_REST = r"""
const opening = session.openStudyFolder(FOLDER);
await until("the folder", () => state() === "locked");
note("choosing the folder again locks the study", $("studyHome").hidden);
await password("not the password");
await until("the complaint", () => $("studyPassword").open && !$("studyPassError").hidden);
note("a wrong password is asked for again", $("studyPassError").textContent !== "");
await password(PASSWORD);
await opening;
await until("the study", () => state() === "unlocked" && session.SESSION.study);
const listed = () => session.SESSION.study.interviews.map(item => [item.name, item.paths.length > 0, item.stage]);
note("the study lists its interviews: one has no recording, two have no work", listed());
note("the bar is the study's, and has no interview yet", [$("tabStudy").textContent, $("barInterview").hidden, $("hints").hidden]);
const inList = name => [...$("studyList").querySelectorAll(".study-item")]
  .find(row => row.querySelector(".row-name").textContent.startsWith(name));
const hints = () => [...$("hintKeys").children].map(hint => hint.textContent);
/* The search field: typing in it, and a key in it. */
const searchFor = async text => {
  $("searchField").focus();
  $("searchField").value = text;
  $("searchField").dispatchEvent(new Event("input", {bubbles: true}));
  await until("the search", () => searching.SEARCH.query === text && (!text || searching.SEARCH.matches.length));
};
const inField = key => $("searchField").dispatchEvent(new KeyboardEvent("keydown", {key, bubbles: true}));
/* The menu of an interview's line, and one of its entries. */
const fromMenu = (name, what) => {
  inList(name).querySelector("[data-more]").click();
  $("rowMenu").querySelector(`[data-do="${what}"]`).click();
};

// Its recording is not there: the menu of its line offers to say where it is.
inList("Interview_01").querySelector("[data-more]").click();
note("the menu of an interview without its recording offers to find it",
     [...$("rowMenu").querySelectorAll("[data-do]")].map(item => item.dataset.do));
document.body.click();

inList("Interview_01").click();
await until("proofreading", () => state() === "open" && transcript.PROOF.turns.length > 0 && !$("proofreadingView").hidden);
await until("the check", () => !transcript.PROOF.loading);
note("an interview with work opens at once, in proofreading", [transcript.PROOF.turns.map(turn => turn.text), transcript.PROOF.error]);
note("its turns are drawn", $("proofTurns").querySelectorAll("article").length);
await language.switchUiLanguage("ru", {remember: false});
note("a change of the interface language reaches the labels of the speakers' names",
     [...$("speakerNames").querySelectorAll(".speaker-label")]
       .map(label => label.textContent === tr("speaker.n", {n: label.nextElementSibling.dataset.speaker})));
await language.switchUiLanguage("en", {remember: false});
note("the bar names it and shows its tabs; the strip says what the keys do",
     [$("barName").textContent, $("barInterview").hidden, $("tabProofreading").classList.contains("active"), hints()]);
turns.focusTurn(transcript.PROOF.turns[0].id, 0);
await wait(100);
// A Mac writes the keys that delete otherwise.
note("with the caret in a turn the hints are of the turn", hints().map(hint => hint.replace(/^Delete\/Fn\+Delete/, "Backspace/Delete")));
document.activeElement.blur();

const turn = transcript.PROOF.turns[1];
const edited = await transcript.sendEdit(revision => app.interview_retext(revision, turn.id, "My name is Anna Petrovna."));
note("an edit comes back as the new text", [edited.ok, transcript.PROOF.turns[1].text, transcript.PROOF.revision]);
await transcript.undoProof();
note("undo takes it back", transcript.PROOF.turns[1].text);
await transcript.redoProof();
note("redo makes it again", transcript.PROOF.turns[1].text);
$("btnUndo").click();
await until("the undo", () => transcript.PROOF.turns[1].text === "My name is Anna.");
note("the buttons in the bar do the same", [$("btnUndo").disabled, $("btnRedo").disabled]);
$("btnRedo").click();
await until("the redo", () => transcript.PROOF.turns[1].text === "My name is Anna Petrovna.");

note("an edit of an older revision is stale", await thrown(() => app.interview_merge(0, turn.id)));
const stale = await transcript.sendEdit(() => app.interview_merge(0, turn.id));
note("and through sendEdit it is a reply, with the page up to date", [stale.kind, transcript.PROOF.revision]);
const joined = await transcript.sendEdit(revision => app.interview_merge(revision, turn.id));
note("an edit that does not fit is refused with a message", [joined.ok, joined.error !== ""]);
note("an operation the state does not allow is refused", await thrown(() => app.transcribe(2)));
note("a call that does not fit the operation fails", await thrown(() => app.interview_merge("x")));
note("an operation that does not exist is an error", await thrown(() => app.no_such_operation()));

note("the study remembers a word", (await app.study_add_word("gizmo")).words);

await anonymization.openAnonymizer();
await until("the search for personal data",
            () => !anonymization.ANON.scanning && (anonymization.ANON.view || anonymization.ANON.error), 120000);
// In a block: the names here are of these steps only.
{
const key = () => anonymization.ANON.view.groups.map(group => [group.category, group.pseudonym, group.decision]);
const firstChip = () => document.querySelector("#anonTurns .chip");
const press = (key, code) => document.dispatchEvent(new KeyboardEvent("keydown", {key, code: code || key, bubbles: true}));
note("the anonymization tab shows the key", [anonymization.ANON.error, key()]);
note("a group nobody decided on is a dashed chip", firstChip().className);
note("with nothing selected the hints say how to go on", hints());
firstChip().click();
note("a click selects it, opens it in the key and saves nothing",
     [anonymization.ANON.selected, !!document.querySelector("#key .key-detail"), key()[0][2]]);
note("and the hints are of what the keys do to it", hints());
press("Enter");
await until("the mask", () => key()[0][2] === "masked");
note("Enter masks it under the pseudonym worked out for it", [key(), firstChip().classList.contains("masked")]);
press(" ", "Space");
await until("the group left visible", () => key()[0][2] === "visible");
note("Space leaves it visible", firstChip().className);
press("Delete");
await until("the group thrown out", () => !key().length);
note("Delete says it is not personal data", [firstChip(), anonymization.ANON.view.dismissed.map(entry => entry.spans.length)]);
document.querySelector('#key [data-fold="dismissed"]').click();
document.querySelector("#key [data-restore]").click();
await until("the occurrence put back", () => key().length);
note("put back, it is free again and selected", [key()[0][2], anonymization.ANON.selected !== null]);
const field = document.querySelector("#key .key-pseudonym");
field.focus();
field.value = "Guest";
field.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true}));
await until("the typed pseudonym", () => key()[0][2] === "masked");
note("a typed pseudonym masks it", [key(), anonymization.ANON.view.groups[0].typed]);
anonymization.selectInAnon(null);
await anonymization.undoAnon();
note("undo takes the decision back and selects the group it was about", [key(), anonymization.ANON.selected]);

// Words selected in the text: a button by them says they can be marked.
const range = document.createRange();
range.selectNodeContents(document.querySelector('#anonTurns [data-w="3"]'));
getSelection().removeAllRanges();
getSelection().addRange(range);
anonymization.placeMarkHint();
const hint = document.getElementById("markHint");
hint.click();
note("selected words get a button that opens what they can be marked as",
     [!document.getElementById("anonMenu").hidden, hint.hidden, document.querySelectorAll("#anonMenu button").length > 5]);
anonymization.hideAnonMenu();
getSelection().removeAllRanges();

// One more name, so that there are two groups: an occurrence is moved, groups are merged.
await transcript.sendEdit(revision => app.interview_mark(revision, [3, 3], "person"));
anonymization.renderAnon();
const groups = () => anonymization.ANON.view.groups.map(group => [group.decision, group.occurrences.map(occurrence => occurrence.key)]);
note("words marked by hand are a masked group at once", groups());
const marked = anonymization.ANON.view.groups[0].key;
const menuOn = node => node.dispatchEvent(new MouseEvent("contextmenu", {bubbles: true, cancelable: true, clientX: 50, clientY: 50}));
const pick = async label => {
  const items = [...document.querySelectorAll("#anonMenu button")];
  items.find(item => item.textContent.includes(label)).click();
};
menuOn(document.querySelector('#anonTurns .chip[data-g="' + marked + '"]'));
note("a right-click on a chip offers what can be done to the occurrence and to its group",
     [...document.querySelectorAll("#anonMenu button")].length > 4);
await pick(tr("key.move_to_group"));
document.querySelector("#anonMenu button").click();
await until("the occurrence moved", () => groups().length === 1);
note("an occurrence moved to another group is fixed there", [groups(), !document.getElementById("toast").hidden]);
await anonymization.undoAnon();
note("and undo brings its group back", groups().length);
// A drag: the row of one group, by its handle, onto the row of the other.
const at = node => { const box = node.getBoundingClientRect(); return {clientX: box.left + box.width / 2, clientY: box.top + box.height / 2}; };
const grip = document.querySelector('#key .key-row[data-g="' + marked + '"] .key-grip');
grip.dispatchEvent(new PointerEvent("pointerdown", {bubbles: true, button: 0, ...at(grip)}));
const onto = document.querySelector('#key .key-row[data-drop]:not([data-g="' + marked + '"])');
window.dispatchEvent(new PointerEvent("pointermove", at(onto)));
note("a group held over another says what a drop would do", [onto.classList.contains("drop"), onto.dataset.says]);
window.dispatchEvent(new PointerEvent("pointerup", at(onto)));
await until("the merge", () => groups().length === 1);
note("dropped, the two are one group, which is selected",
     [groups()[0][1].length, anonymization.ANON.selected === anonymization.ANON.view.groups[0].key]);
const rename = document.querySelector("#key .key-rename");
rename.focus();
rename.value = "The guest";
rename.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true}));
await until("the name", () => anonymization.ANON.view.groups[0].named);
note("the group is called what the person typed", anonymization.ANON.view.groups[0].name);
document.querySelector("#key [data-out]").click();
await until("the occurrence moved out", () => groups().length === 2);
note("moved out, words marked by hand are a masked group of their own again", groups());

// The text search finds the original words, so the masked "name" too.
await searchFor("name");
note("a search finds the original words, a masked one too", searching.SEARCH.matches);
await searchFor("");
inField("Escape");
}

// A step made in proofreading is not taken back from anonymization unseen: the
// button wears that tab's number, the first press goes there and says so, the next undoes.
{
const marked = transcript.PROOF.turns[0].id;
await transcript.sendEdit(revision => app.interview_set_topic(revision, marked, "A topic"));
note("undo wears the number of the tab its step was made in", [$("undoTab").hidden, $("undoTab").textContent, $("redoTab").hidden]);
$("btnUndo").click();
await until("proofreading", () => !$("proofreadingView").hidden);
note("the first press goes there, says so and undoes nothing",
     [transcript.PROOF.turns[0].topic_start, !$("toast").hidden, $("undoTab").hidden]);
$("btnUndo").click();
await until("the undo", () => !transcript.PROOF.turns[0].topic_start);
note("the next press undoes, and what comes next is the other tab's again", [$("undoTab").textContent, $("redoTab").hidden]);
await anonymization.openAnonymizer();
note("back in anonymization, redo is the one that would leave", [$("undoTab").hidden, $("redoTab").textContent]);
}

// Export: everything found is decided, and the name for the files is not the interview's.
$("tabExport").click();
await until("the export", () => exporting.EXPORT.info && !$("exportView").hidden);
note("the export tab has a made-up name, and saving is open once everything is decided",
     [$("exportName").value, $("exportGate").className, $("btnSaveText").disabled, $("exportSaved").textContent, $("hints").hidden]);
$("exportName").value = "Talk with Anna";
$("exportName").dispatchEvent(new Event("change", {bubbles: true}));
await until("the name", () => exporting.EXPORT.info.name === "Talk with Anna");
note("a name that gives away what is masked is said so", [$("exportLeak").hidden, exporting.EXPORT.info.leaks]);

// The study's list says where the interview was left, and it opens there again.
$("tabStudy").click();
await until("the list", () => listed()[0][2] === "export");
note("the list says the tab the interview was left on", [listed(), inList("Interview_01").querySelector(".row-stage").textContent]);
fromMenu("Interview_01", "rename");
const naming = $("studyList").querySelector(".row-name input");
naming.value = "Anna, first";
naming.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true}));
await until("the name", () => listed()[0][0] === "Anna, first");
note("renamed in the list, it is called so in the bar too", [$("barName").textContent, !!inList("Anna, first")]);
await app.open_interview(session.SESSION.study.interviews[2].key);
await until("the other recording", () => state() === "chosen");
inList("Anna, first").click();
await until("the interview again", () => state() === "open" && !$("exportView").hidden && exporting.EXPORT.info, 120000);
note("opened again, it is on the tab it was left on", [$("tabExport").classList.contains("active"), $("exportName").value]);
$("tabStudy").click();

// A recording without work: chosen, transcribed, and then it is an interview.
inList("Interview_02").click();
await until("the recording", () => state() === "chosen");
note("a recording without work is chosen: what its transcription needs stands under its line",
     [$("choicePanel").hidden, $("choicePanel").previousElementSibling === inList("Interview_02"),
      $("interviewName").value, $("choiceFiles").textContent, $("barInterview").hidden, transcript.PROOF.turns.length]);
$("interviewName").value = "The second";
$("btnTranscribe").click();
await until("the interview", () => state() === "open" && transcript.PROOF.turns.length > 0, 30000);
note("its transcription ends in an open interview, in proofreading",
     [transcript.PROOF.turns.map(item => item.text), $("barName").textContent, $("proofreadingView").hidden]);
note("and the list knows its work, under the name it was given", listed());

// The marks, the position and the flag's menu, in the turns as they are drawn.
await until("the check", () => !transcript.PROOF.loading && transcript.PROOF.issues.length > 0);
const marked = name => CSS.highlights.has(name) ? CSS.highlights.get(name).size : 0;
const flags = () => transcript.PROOF.issues.length;
const second = transcript.PROOF.turns[1];
const box = turns.editorOfTurn(second.id);
note("(the flags)", transcript.PROOF.issues.map(flag => [flag.text, flag.score, flag.suggestions]));
note("every flag is marked at once, also in the turn with the caret",
     [flags() > 1, marked("flag-faint") + marked("flag-plain") === flags()]);
turns.focusTurn(second.id, 7);
await wait(300);
note("the caret in a word puts the position and the audio at that word",
     [player.PLAYER.available, player.PLAYER.current, player.playerTime(), marked("position")]);
// A hidden window draws no frames, and the position moves on them.
window.requestAnimationFrame = frame => setTimeout(frame, 16);
player.togglePlayback();
await wait(2500);
note("while the audio plays, the position moves with it and the caret is hidden",
     [$("proofAudio").paused, player.PLAYER.current > 3, $("btnProofPlay").classList.contains("playing"),
      $("proofTurns").classList.contains("playing")]);
player.pause();
await wait(300);
note("a pause puts the caret at the word that was sounding",
     [$("proofAudio").paused, turns.selectedWords().first === player.PLAYER.words[player.PLAYER.current].index,
      $("btnProofPlay").classList.contains("playing")]);

const chosen = document.createRange();
chosen.setStart(box.firstChild, 6);    // inside "morning"
chosen.setEnd(box.firstChild, 14);     // inside "to"
window.getSelection().removeAllRanges();
window.getSelection().addRange(chosen);
await wait(300);
note("a selection is what is played over and over, as whole words", [player.PLAYER.loop, player.playerTime()]);
player.togglePlayback();
await wait(3200);                      // the two words last two and a half seconds
note("and it starts over at its end, with the position never past it",
     [$("proofAudio").paused, player.playerTime() < 13, player.PLAYER.current <= 4]);
player.pause();
note("a pause leaves the selection", [window.getSelection().isCollapsed, $("proofAudio").paused]);
window.getSelection().collapseToStart();
await wait(300);
note("and a caret ends it", player.PLAYER.loop);

const before = flags();
const spot = [...CSS.highlights.get("flag-faint")].find(range => box.contains(range.startContainer)).getBoundingClientRect();
box.dispatchEvent(new MouseEvent("contextmenu", {bubbles:true, cancelable:true,
  clientX:spot.left + spot.width / 2, clientY:spot.top + spot.height / 2}));
note("a right-click on a flagged word opens its menu",
     [$("proofMenu").hidden, [...$("proofMenu").querySelectorAll("button")].map(button => button.textContent)]);
$("proofMenu").querySelector('[data-flag-action="keep"]').click();
await until("the flag to go", () => flags() === before - 1);
note("keeping the word takes its flag away", [$("proofMenu").hidden, flags() === before - 1]);

const kept = document.createRange();
kept.setStart(box.firstChild, 0);      // the word that was kept: nothing is flagged there now
kept.setEnd(box.firstChild, 4);
window.getSelection().removeAllRanges();
window.getSelection().addRange(kept);
const plain = kept.getBoundingClientRect();
box.dispatchEvent(new MouseEvent("contextmenu", {bubbles:true, cancelable:true,
  clientX:plain.right - 4, clientY:plain.top + plain.height / 2}));
note("a right-click where nothing is flagged leaves the selection to the system's menu",
     [$("proofMenu").hidden, window.getSelection().toString()]);
window.getSelection().collapseToStart();
await wait(300);

// A flag goes as soon as its word is typed in, and comes back with the check.
const left = flags();
turns.focusTurn(second.id, 7);         // inside "morning", which is flagged
document.execCommand("insertText", false, "x");
note("a flag goes when its word is typed in", flags() === left - 1);
await until("the check", () => flags() === left, 6000);
note("and the check flags what the word reads now", transcript.PROOF.issues.some(flag => flag.text === "moxrning"));
await transcript.undoProof();

// A speaker's name, given in the rail, stands at the speaker's turns.
const name = $("speakerNames").querySelector('[data-speaker="2"]');
name.value = "Anna";
name.dispatchEvent(new Event("change", {bubbles:true}));
await until("the name", () => transcript.PROOF.names.get(2) === "Anna");
await wait(200);
const chip = box.closest(".proof-turn").querySelector("select.proof-speaker");
note("a speaker's name stands at the turns, in the speaker's colour",
     [chip.selectedOptions[0].textContent.trim(), chip.classList.contains("speaker-2")]);

// Typing, and undo by the shortcut with the caret in the text.
turns.focusTurn(second.id, 0);
document.execCommand("insertText", false, "Well, ");
await until("the save", () => transcript.PROOF.turns[1].text.startsWith("Well, "), 5000);
turns.focusTurn(second.id, 13);        // inside "morning", one word further along than it was
await wait(300);
note("after typing, a word still sounds where it did", [player.PLAYER.current, player.playerTime()]);
const undo = () => document.dispatchEvent(new KeyboardEvent("keydown", {code:"KeyZ", key:"z", metaKey:true, bubbles:true, cancelable:true}));
undo();
await until("the undo", () => !transcript.PROOF.turns[1].text.startsWith("Well, "), 5000);
note("undo in the text is the application's, and the turn with the caret is rewritten",
     [transcript.PROOF.turns[1].text, box.textContent, document.activeElement === box]);

// Enter in the search field takes the position, and the audio, to a match:
// "morning" starts at 1 s and at 11 s. Last of the steps with `box`: a turn
// the caret leaves is drawn anew.
await searchFor("morning");
inField("Enter");
note("Enter moves the position and the audio to the match, which stays paused",
     [player.playerTime() === [1, 11][searching.SEARCH.current], $("proofAudio").paused]);
inField("Escape");
note("Esc leaves the field, takes the marks away and plays nothing",
     [document.activeElement === $("searchField"), CSS.highlights.get("match").size + CSS.highlights.get("match-current").size, $("proofAudio").paused]);
await searchFor("");
inField("Escape");

// Transcribed again, from the menu of its line: the page asks first, and the work is replaced.
await transcript.sendEdit(revision => app.interview_retext(revision, transcript.PROOF.turns[0].id, "Changed."));
$("tabStudy").click();
fromMenu("The second", "again");
await until("the question", () => $("askDialog").open);
note("it asks first, and how many speakers to listen for", [$("askTitle").textContent, !!$("againSpeakers")]);
$("askCancel").click();
await wait(500);
note("a no leaves the work", [state(), transcript.PROOF.turns[0].text]);
fromMenu("The second", "again");
await until("the question", () => $("askDialog").open);
$("askOk").click();
await until("the new interview", () => state() === "open" && transcript.PROOF.revision === 0 && transcript.PROOF.turns.length > 0, 30000);
note("a yes replaces the work, and the interview keeps its name", [transcript.PROOF.turns.map(item => item.text), $("barName").textContent]);

// A transcription that is stopped.
$("tabStudy").click();
inList("Slow_03").click();
await until("the recording", () => state() === "chosen");
$("btnTranscribe").click();
await until("the transcription", () => state() === "transcribing" && !$("transcriptionProgress").hidden);
note("while it runs, nothing else is chosen",
     [$("btnOtherStudy").disabled, $("btnChooseMedia").disabled, inList("Anna, first").classList.contains("busy"),
      $("choiceForm").hidden, await thrown(() => app.open_interview("x"))]);
await until("its progress", () => $("transcriptionProgress").querySelector(".progress-message").textContent !== "");
note("the transcription is shown as the download was",
     [$("transcriptionProgress").querySelector(".progress-message").textContent,
      $("transcriptionProgress").querySelector(".progress-fill").style.width, $("downloadProgress").hidden]);
$("transcriptionProgress").querySelector(".job-stop").click();
await until("the stop", () => state() === "chosen", 30000);
note("stopped, the recording is chosen as before", [$("transcriptionProgress").hidden, $("choiceForm").hidden, $("transcribeError").textContent]);

// An interview made by mistake is deleted from the menu of its line.
fromMenu("The second", "delete");
await until("the question", () => $("askDialog").open);
note("the question names the file and what is not saved",
     [$("askBody").querySelector("code").textContent, !!$("deleteRecording"), $("askBody").querySelector(".ask-lost").textContent !== ""]);
$("askOk").click();
await until("the deletion", () => !listed().some(item => item[0] === "The second"));
note("deleted, its recording is a recording without work again", listed());

await session.openStudyFolder(FOLDER + "-absent");
note("a folder that is not there is said so", [$("transcribeError").textContent !== "", state()]);
"""

EXPECTED = {
    "while models are downloaded, the welcome screen shows the download in place of the ways into a study": [
        True, "Downloading the models", "50%", True,
    ],
    "a new study is created and unlocked": ["unlocked", ""],
    "if the study's list cannot be read, the welcome screen says why and offers another folder": [
        False, True, "the folder cannot be read", False,
    ],
    "the list is shown once it can be read, and the complaint is gone": [True, False, ""],
    "choosing the folder again locks the study": True,
    "a wrong password is asked for again": True,
    "the study lists its interviews: one has no recording, two have no work": [
        ["Interview_01", False, "proofreading"], ["Interview_02", True, ""], ["Slow_03", True, ""],
    ],
    "the bar is the study's, and has no interview yet": ["study", True, True],
    "the menu of an interview without its recording offers to find it": ["rename", "find", "delete"],
    "an interview with work opens at once, in proofreading": [["What is your name ?", "My name is Anna."], ""],
    "its turns are drawn": 2,
    "a change of the interface language reaches the labels of the speakers' names": [True, True],
    "the bar names it and shows its tabs; the strip says what the keys do": [
        "Interview_01", False, True, ["Right-click an underlined word for suggestions"],
    ],
    "with the caret in a turn the hints are of the turn": [
        "Enter split the turn", "Backspace/Delete at the edge of a turn: join turns",
    ],
    "an edit comes back as the new text": [True, "My name is Anna Petrovna.", 1],
    "undo takes it back": "My name is Anna.",
    "redo makes it again": "My name is Anna Petrovna.",
    "the buttons in the bar do the same": [True, False],
    "an edit of an older revision is stale": "stale",
    "and through sendEdit it is a reply, with the page up to date": ["stale", 5],
    "an edit that does not fit is refused with a message": [False, True],
    "an operation the state does not allow is refused": "refused",
    "a call that does not fit the operation fails": "failed",
    "an operation that does not exist is an error": "Error",
    "the study remembers a word": ["gizmo"],
    "the anonymization tab shows the key": ["", [["person", "Персона 1", None]]],
    "a group nobody decided on is a dashed chip": "chip free",
    "with nothing selected the hints say how to go on": [
        "Tab next unreviewed", "Select words to mask them", "Right-click a chip or a row of the key for more",
    ],
    "a click selects it, opens it in the key and saves nothing": ["w9-10", True, None],
    "and the hints are of what the keys do to it": [
        "Enter mask and go on", "Space leave visible", "Del not personal data", "Esc deselect",
    ],
    "Enter masks it under the pseudonym worked out for it": [[["person", "Персона 1", "masked"]], True],
    "Space leaves it visible": "chip visible sel",
    "Delete says it is not personal data": [None, [1]],
    "put back, it is free again and selected": [None, True],
    "a typed pseudonym masks it": [[["person", "Guest", "masked"]], True],
    "undo takes the decision back and selects the group it was about": [[["person", "Персона 1", None]], "w9-10"],
    "selected words get a button that opens what they can be marked as": [True, True, True],
    "words marked by hand are a masked group at once": [["masked", ["w3-3"]], [None, ["w9-10"]]],
    "a right-click on a chip offers what can be done to the occurrence and to its group": True,
    "an occurrence moved to another group is fixed there": [[["masked", ["w3-3", "w9-10"]]], True],
    "and undo brings its group back": 2,
    "a group held over another says what a drop would do": [True, "merge into this"],
    "dropped, the two are one group, which is selected": [2, True],
    "the group is called what the person typed": "The guest",
    "moved out, words marked by hand are a masked group of their own again": [["masked", ["w3-3"]], ["masked", ["w9-10"]]],
    "a search finds the original words, a masked one too": [[0, 13, 17], [1, 3, 7]],
    "undo wears the number of the tab its step was made in": [False, "1", True],
    "the first press goes there, says so and undoes nothing": [True, True, True],
    "the next press undoes, and what comes next is the other tab's again": ["2", True],
    "back in anonymization, redo is the one that would leave": [True, "1"],
    "the export tab has a made-up name, and saving is open once everything is decided": [
        "Interview 1", "export-gate open", False, "Not saved yet.", True,
    ],
    "a name that gives away what is masked is said so": [False, ["Anna"]],
    "the list says the tab the interview was left on": [
        [["Interview_01", False, "export"], ["Interview_02", True, ""], ["Slow_03", True, ""]], "Export",
    ],
    "renamed in the list, it is called so in the bar too": ["Anna, first", True],
    "opened again, it is on the tab it was left on": [True, "Talk with Anna"],
    "a recording without work is chosen: what its transcription needs stands under its line": [
        False, True, "Interview_02", "Interview_02.wav (00:20)", True, 0,
    ],
    "its transcription ends in an open interview, in proofreading": [
        ["Good morning.", "Good morning to you."], "The second", False,
    ],
    "and the list knows its work, under the name it was given": [
        ["Anna, first", False, "export"], ["Slow_03", True, ""], ["The second", True, "proofreading"],
    ],
    "every flag is marked at once, also in the turn with the caret": [True, True],
    "the caret in a word puts the position and the audio at that word": [True, 3, 11, 1],
    "while the audio plays, the position moves with it and the caret is hidden": [False, True, True, True],
    "a pause puts the caret at the word that was sounding": [True, True, False],
    "a selection is what is played over and over, as whole words": [[3, 4], 11],
    "and it starts over at its end, with the position never past it": [False, True, True],
    "a pause leaves the selection": [False, True],
    "and a caret ends it": None,
    "a right-click on a flagged word opens its menu": [False, ["Keep as it is", "Remember the word"]],
    "keeping the word takes its flag away": [True, True],
    "a right-click where nothing is flagged leaves the selection to the system's menu": [True, "Good"],
    "a flag goes when its word is typed in": True,
    "and the check flags what the word reads now": True,
    "a speaker's name stands at the turns, in the speaker's colour": ["Anna", True],
    "after typing, a word still sounds where it did": [4, 11],
    "undo in the text is the application's, and the turn with the caret is rewritten": [
        "Good morning to you.", "Good morning to you.", True,
    ],
    "Enter moves the position and the audio to the match, which stays paused": [True, True],
    "Esc leaves the field, takes the marks away and plays nothing": [False, 0, True],
    "it asks first, and how many speakers to listen for": ["Transcribe “The second” again", True],
    "a no leaves the work": ["open", "Changed."],
    "a yes replaces the work, and the interview keeps its name": [["Good morning.", "Good morning to you."], "The second"],
    "while it runs, nothing else is chosen": [True, True, True, True, "refused"],
    "the transcription is shown as the download was": ["Listening", "50%", True],
    "stopped, the recording is chosen as before": [True, False, ""],
    "the question names the file and what is not saved": ["Interview_02.interview.alumenans", True, True],
    "deleted, its recording is a recording without work again": [
        ["Anna, first", False, "export"], ["Interview_02", True, ""], ["Slow_03", True, ""],
    ],
    "a folder that is not there is said so": [True, "chosen"],
}

# Stands in for the downloader: it reports its progress, and after a while
# removes the file that says a model is missing.
DOWNLOADER = r"""
import json, sys, time
from pathlib import Path

print(json.dumps({"type": "progress", "message": "Downloading the models", "fraction": 0.5}), flush=True)
time.sleep(3)
Path(sys.argv[1]).unlink()
"""

# Stands in for the transcription worker, speaking its protocol: two turns
# at once, or, for a recording named "Slow", nothing until it is stopped.
WORKER = r"""
import argparse, json, sys, time
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--language", required=True)
parser.add_argument("command")
parser.add_argument("source", type=Path, nargs="+")
parser.add_argument("--speakers", type=int, required=True)
args = parser.parse_args()
source = args.source[0]
print(json.dumps({"type": "progress", "message": "Listening", "fraction": 0.5}), flush=True)
if source.stem.startswith("Slow"):
    time.sleep(600)


def turn(speaker, start, text):
    words = [{"text": word, "start": start + index, "end": start + index + 0.5} for index, word in enumerate(text.split())]
    return {"speaker": speaker, "start": start, "end": start + len(words), "text": text, "words": words}


turns = [turn(1, 0.0, "Good morning."), turn(2, 10.0, "Good morning to you.")]
result = {"duration": 20.0, "turns": turns}
print(json.dumps({"type": "result", "transcript": result}), flush=True)
"""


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

    # Written behind the study's back, as a file that was already there.
    InterviewStore.create(
        interview_path_for("Interview_01.m4a", study.folder),
        study._secret,
        from_machine_turns([turn(1, 0.0, "What is your name ?"), turn(2, 10.0, "My name is Anna.")]),
        Details(duration=20.0, language=study.language.code, name="Interview_01"),
    ).close()


def fail_the_next_look() -> None:
    """Makes the next look at the study's folder fail, and only that one."""

    look = OpenStudy.look

    def fail(study):
        OpenStudy.look = look
        raise OSError("the folder cannot be read")

    OpenStudy.look = fail


def walk(window, api, folder: Path, failures: list[str]) -> None:
    def stage(body: str) -> None:
        """Runs a stage in the page and reports what it noted."""

        script = (
            "(async () => {" + PRELUDE + "try {" + body + "} catch (error){"
            ' note("THE STAGE STOPPED", String(error) + " " + String(error && error.stack)); }'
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
            fail_the_next_look()
            stage(WITHOUT_A_LIST)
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
    # Two recordings to transcribe. Nothing listens to them: the worker is a
    # stand-in. The first can be played: twenty seconds of silence.
    with wave.open(str(folder / "Interview_02.wav"), "wb") as silence:
        silence.setparams((1, 2, 8000, 0, "NONE", "NONE"))
        silence.writeframes(bytes(2 * 8000 * 20))
    (folder / "Slow_03.m4a").write_bytes(b"not a recording")
    worker = home / "worker.py"
    worker.write_text(WORKER, encoding="utf-8")
    recording_operations._transcriber = lambda paths, language, speakers: Job(
        [str(worker), "--language", language, "transcribe", *map(str, paths), "--speakers", str(speakers)]
    )
    # The real models first, so that the only download the page shows is
    # the stand-in's: a model is said to be missing while this file exists.
    wanted = models.of(languages.get("ru"))
    if models.missing(wanted):
        print("downloading the models of the Russian pack")
        models.download_missing(wanted, lambda message, fraction: None)
    pretended = home / "a-model-is-missing"
    pretended.touch()
    downloader = home / "downloader.py"
    downloader.write_text(DOWNLOADER, encoding="utf-8")
    really_missing = models.missing
    models.missing = lambda wanted: ["a model"] if pretended.exists() else really_missing(wanted)
    study_operations._downloader = lambda language: Job([str(downloader), str(pretended)])
    # This Window is never shown: the walk opens a hidden one of its own,
    # and nothing here opens a dialog.
    api = AppApi(Window())
    server = Server(api._session)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    failures: list[str] = []
    try:
        window = webview.create_window(
            "ALumenans",
            f"http://127.0.0.1:{server.server_port}/?lang=en&{SESSION_PARAMETER}={SESSION_SECRET}",
            js_api=api,
            hidden=True,
        )
        webview.start(walk, (window, api, folder, failures))
    finally:
        api._session.close()
        server.shutdown()
        server.server_close()
        shutil.rmtree(home, ignore_errors=True)
    if failures:
        print("\nThe log of the walk:\n" + "\n".join(log.lines))
    print("the walk failed" if failures else "the walk passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
