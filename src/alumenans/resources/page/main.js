/* Wires the page's events to its functions. The only file that runs code when loaded. */

import {$, isTypingTarget} from "./dom.js";
import {app, reportError} from "./client.js";
import {currentMode, drawHints, switchMode} from "./tabs.js";
import {
  LAST_STUDY,
  SESSION,
  addPart,
  cancelTranscription,
  chooseRecording,
  hear,
  hideRowMenu,
  loadLastStudy,
  openInterview,
  openRowMenu,
  openStudyFolder,
  refreshStudy,
  renameStudy,
  renderSession,
  startTranscription
} from "./session.js";
import {forgetOriginal, nameForExport, openExport, saveText} from "./export.js";
import {PROOF, redoProof, sendEdit, undoProof} from "./transcript.js";
import {TYPING, caretOffset, joinTurns, saveTurn, saveTyping, splitTurnAtCaret} from "./turn.js";
import {
  PLAYER,
  followCaret,
  keepingScroll,
  moveAlongTrack,
  partEnded,
  pause,
  playerDuration,
  proofAudio,
  renderPlayerState,
  startPlayerFrames,
  togglePlayback
} from "./player.js";
import {
  hideFlagMenu,
  openFlagMenu,
  renderProof,
  showProofTurn,
  turnIndexOf
} from "./proofreading.js";
import {
  anonKeyPressed,
  anonTextClicked,
  dragEnded,
  dragMoved,
  hideAnonMenu,
  hideMarkHint,
  keyClicked,
  keyFocused,
  keyGripPressed,
  keyLeft,
  markHintClicked,
  openAnonMenu,
  openAnonymizer,
  placeMarkHint,
  redoAnon,
  renderAnon,
  renderSetup,
  undoAnon
} from "./anonymization.js";
import {drawMatches, forgetEditedFlags} from "./marks.js";
import {search, stepMatch} from "./search.js";
import {renderLanguageSwitch, switchUiLanguage} from "./language.js";

window.addEventListener("error", event => reportError("page", event.error || event.message));
window.addEventListener("unhandledrejection", event => reportError("page", event.reason));

/* The list of interviews is looked at again when it comes into view: the
   work on the open one may have changed what it says. */
$("tabStudy").onclick = () => { switchMode("study"); void refreshStudy(); };
$("tabProofreading").onclick = () => switchMode("proofreading");
$("tabAnonymizer").onclick = openAnonymizer;
$("tabExport").onclick = openExport;
$("btnChooseMedia").onclick = chooseRecording;
$("btnAddPart").onclick = addPart;
$("btnTranscribe").onclick = startTranscription;
$("btnCancelTranscription").onclick = cancelTranscription;

$("btnStudyFolder").onclick = $("btnOtherStudy").onclick = () => void openStudyFolder();
$("btnLastStudy").onclick = () => void openStudyFolder(LAST_STUDY.folder);
$("btnRenameStudy").onclick = renameStudy;
$("askCancel").onclick = () => $("askDialog").close("cancel");
/* Cancel is a plain button, not the form's submit: that leaves OK as the
   default, so Enter in a password field confirms rather than cancels. */
$("studyPassCancel").onclick = () => $("studyPassword").close("cancel");
/* A click on a line of the list opens it; on its last cell, its menu. The
   panel of the chosen recording stands in the list and is not a line. */
$("studyList").addEventListener("click", event => {
  if (event.target.closest("#choicePanel")) return;
  const more = event.target.closest("[data-more]");
  const item = event.target.closest(".study-item");
  if (more) openRowMenu(more);
  else if (item) openInterview(item.dataset.key);
});
document.addEventListener("mousedown", event => {
  if (!$("rowMenu").contains(event.target)) hideRowMenu();
});

/* The export tab. */
$("exportName").addEventListener("change", event => void nameForExport(event.target.value));
$("btnSaveText").onclick = saveText;
$("btnForget").onclick = forgetOriginal;
$("exportGate").addEventListener("click", event => {
  if (event.target.closest("[data-back]")) void openAnonymizer();
});

/* The search field keeps its keys from the page, where Esc plays the audio
   and Tab goes to the next undecided group. In the field, Esc only leaves it. */
$("searchField").addEventListener("input", () => void search(true));
$("searchField").addEventListener("keydown", event => {
  event.stopPropagation();
  if (event.key === "Enter") stepMatch(event.shiftKey);
  else if (event.key === "Escape") $("searchField").blur();
});
$("searchField").addEventListener("focus", drawMatches);
$("searchField").addEventListener("blur", drawMatches);

/* Undo and redo in the bar do what the shortcuts do. Like the play
   button, they do not take the caret out of the text. */
function stepBack(redo){
  if (currentMode() === "anonymizer") return redo ? redoAnon() : undoAnon();
  return saveTyping().then(() => redo ? redoProof() : undoProof());
}
for (const [button, redo] of [["btnUndo", false], ["btnRedo", true]]){
  $(button).addEventListener("mousedown", event => event.preventDefault());
  $(button).onclick = () => void stepBack(redo);
}
/* The hints follow the caret into a turn and out of it, and into a field
   of the key. */
document.addEventListener("focusin", drawHints);
document.addEventListener("focusout", () => setTimeout(drawHints));

/* While audio plays, a touch of the text stops it first: a person cannot
   attend to two places in the text at once. A click leaves the caret
   where it was put; a key finds it at the word that was sounding. */
$("proofTurns").addEventListener("mousedown", event => {
  if (event.target.closest(".proof-turn-text")) proofAudio().pause();
});
$("proofTurns").addEventListener("keydown", event => {
  if (!event.target.closest(".proof-turn-text") || proofAudio().paused) return;
  if (["Escape", "Shift", "Control", "Alt", "Meta"].includes(event.key)) return;
  pause();
}, true);
$("proofTurns").addEventListener("input", event => {
  const editor = event.target.closest(".proof-turn-text");
  if (!editor) return;
  TYPING.unsaved = editor;
  forgetEditedFlags(editor);
  clearTimeout(TYPING.timer);
  TYPING.timer = setTimeout(() => void saveTurn(editor, false), 1000);
});
/* Undo is the application's, also for what was typed: the engine's own
   knows nothing of the edits that were not typed. */
$("proofTurns").addEventListener("beforeinput", event => {
  if (event.inputType === "historyUndo" || event.inputType === "historyRedo") event.preventDefault();
});
/* Only the words are pasted, never the formatting they came with. */
$("proofTurns").addEventListener("paste", event => {
  if (!event.target.closest(".proof-turn-text")) return;
  event.preventDefault();
  const text = event.clipboardData.getData("text/plain").replace(/\s+/g, " ");
  document.execCommand("insertText", false, text);
});
$("proofTurns").addEventListener("focusout", event => {
  const editor = event.target.closest(".proof-turn-text");
  if (!editor) return;
  if (editor === TYPING.skip) return;
  void saveTurn(editor, true).then(() => keepingScroll(renderProof));
});
/* Enter starts a new turn at the caret. Backspace at the very start of a
   turn joins it to the one before; forward delete at the very end joins
   the next one to it. */
$("proofTurns").addEventListener("keydown", event => {
  const editor = event.target.closest(".proof-turn-text");
  if (!editor || event.isComposing) return;
  if (event.key === "Enter"){
    event.preventDefault();
    splitTurnAtCaret(editor);
    return;
  }
  if (event.key !== "Backspace" && event.key !== "Delete") return;
  const offset = caretOffset(editor);
  const index = turnIndexOf(editor);
  if (event.key === "Backspace" && offset === 0 && index > 0){
    event.preventDefault();
    joinTurns(index);
  } else if (event.key === "Delete" && offset === (editor.textContent || "").length
             && index >= 0 && index + 1 < PROOF.turns.length){
    event.preventDefault();
    joinTurns(index + 1);
  }
});
$("proofTurns").addEventListener("change", event => {
  const choice = event.target.closest("[data-speaker-turn]");
  const turn = choice ? PROOF.turns[turnIndexOf(choice)] : null;
  if (!turn) return;
  void sendEdit(revision =>
    app.interview_set_speaker(revision, turn.id, Number(choice.value)))
    .then(() => keepingScroll(renderProof));
});

/* The button does not take the caret out of the text. */
$("btnProofPlay").addEventListener("mousedown", event => event.preventDefault());
$("btnProofPlay").onclick = togglePlayback;
$("proofPlayerRates").addEventListener("click", event => {
  const button = event.target.closest("[data-rate]");
  if (!button) return;
  PLAYER.rate = Number(button.dataset.rate) || 1;
  proofAudio().playbackRate = PLAYER.rate;
  [...$("proofPlayerRates").children].forEach(item => {
    item.classList.toggle("on", item === button);
  });
});
for (const [name, settled] of [["input", false], ["change", true]]){
  $("proofPlayerTrack").addEventListener(name, event => {
    const duration = playerDuration();
    if (duration) moveAlongTrack(duration * (Number(event.target.value) || 0) / 1000, settled);
  });
}
proofAudio().addEventListener("ended", partEnded);
proofAudio().addEventListener("play", startPlayerFrames);
proofAudio().addEventListener("pause", renderPlayerState);
proofAudio().addEventListener("loadedmetadata", renderPlayerState);
proofAudio().addEventListener("error", () => {
  if (!PLAYER.available) return;
  PLAYER.available = false;
  $("proofPlayer").hidden = true;
  drawHints();
});
/* The caret has moved, and the position with it. While audio plays the
   caret stands still, so every move is the person's and came after the
   pause. */
document.addEventListener("selectionchange", () => {
  if ($("proofreadingView").hidden) return;
  if (proofAudio().paused) followCaret();
  drawHints();
});

/* Undo and redo. Our own, not the browser's: the browser only knows about
   typed letters, and half the edits here are splitting turns and changing
   the speaker, which it doesn't see. */
/* The same shortcuts on anonymization, and the same history. */
document.addEventListener("keydown", event => {
  if ($("anonymizerView").hidden || !(event.ctrlKey || event.metaKey)) return;
  const isKey = (code, letter) =>
    event.code ? event.code === code : (event.key || "").toLowerCase() === letter;
  const isUndo = isKey("KeyZ", "z") && !event.shiftKey;
  const isRedo = isKey("KeyY", "y") || (isKey("KeyZ", "z") && event.shiftKey);
  if (!isUndo && !isRedo) return;
  if (isTypingTarget(document.activeElement)) return;   // in a field the browser does the editing
  if (isUndo && !PROOF.undo) return;
  if (isRedo && !PROOF.redo) return;
  event.preventDefault();
  if (isUndo) void undoAnon(); else void redoAnon();
});

document.addEventListener("keydown", event => {
  if ($("proofreadingView").hidden || !(event.ctrlKey || event.metaKey)) return;
  /* A key is recognised by its position on the keyboard, not by its letter.

     With the Russian layout the same key produces «я», and the check for «z»
     didn't fire: the shortcut failed for exactly those who work with
     Russian text, i.e. for everyone. A key's position doesn't depend on
     the layout. The letter remains a fallback — for layouts
     where the position isn't reported. */
  const place = event.code;
  const keyLetter = (event.key || "").toLowerCase();
  const isKey = (code, latinKey) => place ? place === code : keyLetter === latinKey;
  const isUndo = isKey("KeyZ", "z") && !event.shiftKey;
  const isRedo = isKey("KeyY", "y") || (isKey("KeyZ", "z") && event.shiftKey);
  if (!isUndo && !isRedo) return;
  // In a field outside the turns (a topic's title) the engine does the editing.
  const active = document.activeElement;
  if (active && ["INPUT", "TEXTAREA"].includes(active.tagName)) return;
  event.preventDefault();
  void saveTyping().then(() => {
    if (isUndo && PROOF.undo) return undoProof();
    if (isRedo && PROOF.redo) return redoProof();
  });
});

/* Cmd/Ctrl+F goes to the search field. It is heard in the capture phase, before
   the field stops every key and the turns pause the audio on any key. */
document.addEventListener("keydown", event => {
  if ($("searchField").hidden || !(event.ctrlKey || event.metaKey) || event.code !== "KeyF") return;
  event.preventDefault();
  event.stopPropagation();
  $("searchField").focus();
  $("searchField").select();
}, true);

/* Esc plays and pauses, in the text too: it types nothing. */
document.addEventListener("keydown", event => {
  if ($("proofreadingView").hidden || event.key !== "Escape") return;
  event.preventDefault();
  if ($("proofMenu").hidden) togglePlayback(); else hideFlagMenu();
});
document.addEventListener("mousedown", event => {
  if (!$("proofMenu").contains(event.target)) hideFlagMenu();
});
$("proofTurns").addEventListener("contextmenu", openFlagMenu);

/* Two hyphens in a row while typing are a dash. We catch the second hyphen before
   it gets into the text: otherwise we would have to fix what's already written and
   put the cursor back again. */
$("proofTurns").addEventListener("beforeinput", event => {
  if (event.inputType !== "insertText" || event.data !== "-") return;
  const selection = window.getSelection();
  if (!selection || !selection.rangeCount || !selection.isCollapsed) return;
  const range = selection.getRangeAt(0);
  const node = range.startContainer;
  const at = range.startOffset;
  if (node.nodeType !== 3 || at < 1 || node.data[at - 1] !== "-") return;
  if (at >= 2 && node.data[at - 2] === "-") return;   // a third hyphen is left alone
  event.preventDefault();
  node.deleteData(at - 1, 1);
  node.insertData(at - 1, "—");
  const caret = document.createRange();
  caret.setStart(node, at);
  caret.collapse(true);
  selection.removeAllRanges();
  selection.addRange(caret);
});

$("proofTurns").addEventListener("click", event => {
  const button = event.target.closest("[data-topic-toggle]");
  if (!button) return;
  const turn = PROOF.turns[turnIndexOf(button)];
  if (!turn) return;
  // The button sets a timecode — and nothing else. It must not take the person away
  // from the place where they are working.
  void sendEdit(revision => turn.topic_start
    ? app.interview_remove_topic(revision, turn.id)
    : app.interview_set_topic(revision, turn.id, "")
  ).then(() => keepingScroll(renderProof));
});
$("proofTopics").addEventListener("click", event => {
  const row = event.target.closest("[data-show-turn]");
  if (!row) return;
  showProofTurn(Number(row.dataset.showTurn));
});
$("uiLanguage").onchange = event => void switchUiLanguage(event.target.value);
applyStaticText();
renderLanguageSwitch();

async function bridgeReady(){
  SESSION.bridge = true;
  try {
    const language = await app.get_ui_language();
    if (language.language !== UI_LANG){
      await switchUiLanguage(language.language, {remember: false});
    }
  } catch (_error) {}
  /* Where the person is, is the application's to say: also to a page that
     was loaded again while a study was open. */
  await hear();
  renderSession();
  void loadLastStudy();
}

/* pywebview announces its bridge once, and it may do so before this module
   has run: modules run later than the script in the page used to. A missed
   announcement would be a page that never hears where the person is. */
if (window.pywebview && typeof window.pywebview.api.progress === "function"){
  void bridgeReady();
} else {
  window.addEventListener("pywebviewready", bridgeReady, {once: true});
}

/* The anonymization tab: a click selects and never decides. */
$("sheet").addEventListener("click", anonTextClicked);
$("key").addEventListener("click", keyClicked);
$("key").addEventListener("focusin", keyFocused);
$("key").addEventListener("focusout", keyLeft);
$("key").addEventListener("pointerdown", keyGripPressed);
window.addEventListener("pointermove", dragMoved);
window.addEventListener("pointerup", dragEnded);
$("anonymizerView").addEventListener("contextmenu", openAnonMenu);
/* The hint by selected words: placed when the mouse lets go of them, gone
   when nothing is selected or the text moves under it. */
$("sheet").addEventListener("mouseup", () => setTimeout(placeMarkHint));
$("sheet").addEventListener("scroll", hideMarkHint);
document.addEventListener("selectionchange", () => {
  if (window.getSelection().isCollapsed) hideMarkHint();
});
// Pressing the hint must not take the selection it is about.
$("markHint").addEventListener("mousedown", event => event.preventDefault());
$("markHint").addEventListener("click", markHintClicked);
document.addEventListener("keydown", event => {
  if (!$("anonymizerView").hidden && !document.querySelector("dialog[open]")) anonKeyPressed(event);
});
$("speakerNames").addEventListener("change", event => {
  const field = event.target.closest("[data-speaker]");
  if (!field) return;
  // A name leaves the text as it was checked.
  void sendEdit(revision => app.interview_name_speaker(revision, Number(field.dataset.speaker), field.value.trim()),
                {check:false})
    .then(() => keepingScroll(renderProof));
});

document.addEventListener("mousedown", event => {
  if (!$("anonMenu").contains(event.target)) hideAnonMenu();
});
/* Two is the usual case for an interview, and that's the number the program starts with.

   The selected attribute in the markup isn't enough for this: the browser remembers what
   was chosen last time and restores the choice by the row number in the
   list. When «1 человек» ("1 person") appeared at the top, the old number came to mean
   a different count, and the program silently started with one voice. */
$("speakerCount").value = "2";

renderAnon();
renderSetup();
renderSession();
