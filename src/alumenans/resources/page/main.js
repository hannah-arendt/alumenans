/* Wires the page's events to its functions. The only file that runs code when loaded. */

import {$, esc, isTypingTarget} from "./dom.js";
import {appCall, reportError} from "./client.js";
import {switchMode} from "./tabs.js";
import {
  LAST_STUDY,
  STUDY,
  TRANSCRIBER,
  chooseMedia,
  loadLastStudy,
  openStudyFolder,
  pollTranscription,
  renderTranscriber,
  resetTranscription,
  resumeSavedProject,
  startTranscription,
  stopTranscriptionTimers,
  useRecording
} from "./session.js";
import {EDITS, PROOF, redoProof, sendEdit, undoProof} from "./transcript.js";
import {TYPING, caretOffset, joinTurns, saveTurn, splitTurnAtCaret} from "./turn.js";
import {
  PLAYER,
  highlightCurrentWord,
  keepingScroll,
  nudgeProofPlayback,
  playProofTurn,
  playerDuration,
  proofAudio,
  renderPlayerState,
  repeatLastRange,
  seekPlayer,
  startPlayerFrames,
  toggleProofPlayback
} from "./player.js";
import {
  activeProofIssue,
  focusProofIssue,
  keepProofIssue,
  listenToProofIssue,
  moveProofIssue,
  prepareProofreading,
  rememberProofWord,
  renderProof,
  replaceProofIssue,
  runProofreading,
  selectProofIssue,
  showProofTurn,
  syncProofGuide,
  syncProofNotes,
  turnIndexOf
} from "./proofreading.js";
import {
  applyProofBatch,
  batchSelectedCount,
  openProofBatch,
  renderProofBatch
} from "./replace_everywhere.js";
import {
  CATEGORY_NAMES,
  anonAct,
  anonSelection,
  categoryName,
  hideAnonMenu,
  markSelection,
  openAnonymizer,
  redoAnon,
  renderAnon,
  renderSetup,
  selectInAnon,
  undoAnon
} from "./anonymization.js";
import {askPassword} from "./dialogs.js";
import {renderLanguageSwitch, switchUiLanguage} from "./language.js";

window.addEventListener("error", event => reportError("page", event.error || event.message));
window.addEventListener("unhandledrejection", event => reportError("page", event.reason));

$("tabTranscriber").onclick = () => switchMode("transcriber");
$("tabProofreading").onclick = () => {
  if (PROOF.turns.length) switchMode("proofreading");
  else prepareProofreading();
};
$("tabAnonymizer").onclick = openAnonymizer;
$("btnChooseMedia").onclick = chooseMedia;
$("btnTranscribe").onclick = startTranscription;
$("btnCancelTranscription").onclick = async () => {
  try {
    const response = await appCall("cancel_transcription");
    if (!response.ok) throw new Error(response.error || tr("error.stop_transcription"));
    TRANSCRIBER.status.status = "cancelling";
    TRANSCRIBER.status.message = tr("transcribe.stopping");
    renderTranscriber();
    stopTranscriptionTimers();
    pollTranscription();
  } catch (error) {
    $("transcribeError").textContent = error.message || String(error);
  }
};
$("btnNewTranscription").onclick = resetTranscription;
$("btnToProofreading").onclick = $("tabProofreading").onclick;

$("btnRecheckProof").onclick = async () => {
  await EDITS;   // what was being typed is saved first
  syncProofNotes();
  syncProofGuide();
  await runProofreading();
};
$("btnPreviousProofIssue").onclick = () => moveProofIssue(-1);
$("btnNextProofIssue").onclick = () => moveProofIssue(1);
$("btnResumeProject").onclick = resumeSavedProject;
$("btnStudyFolder").onclick = () => void openStudyFolder();
$("btnLastStudy").onclick = () => void openStudyFolder(LAST_STUDY.folder);
/* Cancel is a plain button, not the form's submit: that leaves OK as the
   default, so Enter in a password field confirms rather than cancels. */
$("passCancel").onclick = () => $("keyPassword").close("cancel");
$("studyPassCancel").onclick = () => $("studyPassword").close("cancel");
$("studyList").addEventListener("click", event => {
  const item = event.target.closest("[data-recording]");
  if (item) void useRecording(Number(item.dataset.recording));
});
$("researcherName").addEventListener("change", event => {
  void appCall("settings", event.target.value).catch(() => {});
});
/* The guide and programme belong to the study, so they are saved into it. */
for (const field of ["interviewGuide"]){
  $(field).addEventListener("change", () => {
    if (!STUDY.folder) return;
    void appCall(
      "study_save_documents",
      STUDY.title,
      $("interviewGuide").value,
      ""
    ).catch(() => {});
  });
}
$("btnProofToAnonymizer").onclick = openAnonymizer;
$("btnUndoProof").onclick = () => { undoProof(); };

$("proofTurns").addEventListener("focusin", event => {
  const editor = event.target.closest(".proof-turn-text");
  if (!editor) return;
  // A new visit to the turn: for undo, everything typed in it is one step.
  delete editor.dataset.saved;
  editor.querySelectorAll("mark").forEach(mark => mark.replaceWith(document.createTextNode(mark.textContent)));
  editor.normalize();
});
$("proofTurns").addEventListener("input", event => {
  const editor = event.target.closest(".proof-turn-text");
  if (!editor) return;
  clearTimeout(TYPING.timer);
  TYPING.timer = setTimeout(() => void saveTurn(editor, false), 1000);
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
  clearTimeout(TYPING.timer);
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
    appCall("interview_set_speaker", revision, turn.id, Number(choice.value)))
    .then(() => keepingScroll(renderProof));
});

$("btnProofPlay").onclick = toggleProofPlayback;
$("proofPlayerRates").addEventListener("click", event => {
  const button = event.target.closest("[data-rate]");
  if (!button) return;
  PLAYER.rate = Number(button.dataset.rate) || 1;
  proofAudio().playbackRate = PLAYER.rate;
  [...$("proofPlayerRates").children].forEach(item => {
    item.classList.toggle("on", item === button);
  });
});
$("btnProofRepeat").onclick = repeatLastRange;
$("proofPlayerTrack").addEventListener("input", event => {
  const duration = playerDuration();
  if (!duration) return;
  seekPlayer(duration * (Number(event.target.value) || 0) / 1000);
  highlightCurrentWord();
  renderPlayerState();
});
/* The part has ended but the conversation hasn't: move to the next one and keep playing. */
proofAudio().addEventListener("ended", () => {
  const nextPart = PLAYER.parts[PLAYER.part + 1];
  if (!nextPart || PLAYER.stopAt !== null) return;
  seekPlayer(nextPart.start, true);
});
proofAudio().addEventListener("play", startPlayerFrames);
proofAudio().addEventListener("pause", renderPlayerState);
proofAudio().addEventListener("loadedmetadata", renderPlayerState);
proofAudio().addEventListener("error", () => {
  if (!PLAYER.available) return;
  PLAYER.available = false;
  $("proofPlayer").hidden = true;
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
  if (isUndo && !PROOF.canUndo) return;
  if (isRedo && !PROOF.canRedo) return;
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
  // While the cursor is inside a turn, the person is editing letters, and undoing
  // them is the browser's job — it remembers every keystroke, while we only remember whole
  // actions. Intercepting here would mean swallowing the undo and giving
  // nothing in return.
  const inTextField = document.activeElement
    && document.activeElement.closest
    && document.activeElement.closest(".proof-turn-text");
  if (inTextField) return;
  if (isUndo && !PROOF.canUndo) return;
  if (isRedo && !PROOF.canRedo) return;
  event.preventDefault();
  if (isUndo) void undoProof(); else void redoProof();
});

document.addEventListener("keydown", event => {
  if (!PLAYER.available || $("proofreadingView").hidden) return;
  if (isTypingTarget(document.activeElement)) return;
  if (event.key === " " || event.code === "Space"){
    event.preventDefault();
    toggleProofPlayback();
  } else if (event.key === "ArrowLeft"){
    event.preventDefault();
    nudgeProofPlayback(-5);
  } else if (event.key === "ArrowRight"){
    event.preventDefault();
    nudgeProofPlayback(5);
  }
});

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
  if (event.target.closest("[data-pause-turn]")){
    proofAudio().pause();
    renderPlayerState();
    return;
  }
  const listen = event.target.closest("[data-listen-turn]");
  if (listen){
    playProofTurn(turnIndexOf(listen));
    return;
  }
  const mark = event.target.closest("[data-proof-issue]");
  if (mark){
    selectProofIssue(mark.dataset.proofIssue);
    return;
  }
  const button = event.target.closest("[data-topic-toggle]");
  if (!button) return;
  const turn = PROOF.turns[turnIndexOf(button)];
  if (!turn) return;
  // The button sets a timecode — and nothing else. It must not take the person away
  // from the place where they are working.
  void sendEdit(revision => turn.topic_start
    ? appCall("interview_remove_topic", revision, turn.id)
    : appCall("interview_set_topic", revision, turn.id, "")
  ).then(() => keepingScroll(renderProof));
});
$("proofIssues").addEventListener("click", event => {
  const button = event.target.closest("[data-proof-action]");
  if (!button) return;
  const issue = PROOF.issues.find(item => item.id === button.dataset.proofId);
  if (!issue) return;
  if (button.dataset.proofAction === "listen"){
    focusProofIssue(issue);
    listenToProofIssue(issue);
  } else if (button.dataset.proofAction === "everywhere"){
    openProofBatch(issue);
  } else if (button.dataset.proofAction === "delete"){
    replaceProofIssue(issue, "");
  } else if (button.dataset.proofAction === "replace"){
    const input = $("proofReplacementInput");
    const replacement = input ? input.value.trim() : "";
    if (!replacement){
      if (input){
        input.setCustomValidity(tr("proof.enter_replacement"));
        input.reportValidity();
        input.setCustomValidity("");
      }
      return;
    }
    replaceProofIssue(issue, replacement);
  } else if (button.dataset.proofAction === "ignore"){
    keepProofIssue(issue);
  } else if (button.dataset.proofAction === "remember"){
    rememberProofWord(issue);
  }
});
$("proofIssues").addEventListener("input", event => {
  if (event.target.id === "proofReplacementInput"){
    const issue = activeProofIssue();
    if (issue) PROOF.replacementDrafts.set(issue.id, event.target.value);
    return;
  }
  const box = event.target.closest("[data-batch-index]");
  if (!box || !PROOF.batch) return;
  const group = PROOF.batch.groups[Number(box.dataset.batchIndex)];
  if (!group) return;
  group.checked = !!box.checked;
  box.closest(".proof-batch-row").classList.toggle("on", group.checked);
  const apply = document.querySelector('[data-batch-action="apply"]');
  const selected = batchSelectedCount();
  if (apply){
    apply.disabled = !selected;
    apply.textContent = tr("proof.replace_checked", {n: selected});
  }
});
$("proofIssues").addEventListener("click", event => {
  const button = event.target.closest("[data-batch-action]");
  if (!button) return;
  if (button.dataset.batchAction === "apply") applyProofBatch();
  else {
    PROOF.batch = null;
    renderProofBatch();
  }
});
$("proofTopics").addEventListener("click", event => {
  const row = event.target.closest("[data-show-turn]");
  if (!row) return;
  showProofTurn(Number(row.dataset.showTurn));
});
function bindTextImport(buttonId, inputId, textareaId){
  $(buttonId).onclick = () => $(inputId).click();
  $(inputId).onchange = event => {
    const file = event.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      $(textareaId).value = String(reader.result || "");
    };
    reader.readAsText(file, "utf-8");
    event.target.value = "";
  };
}

bindTextImport("btnLoadGuide", "guideFile", "interviewGuide");
bindTextImport("btnLoadNotes", "notesFile", "interviewNotes");

$("uiLanguage").onchange = event => void switchUiLanguage(event.target.value);
applyStaticText();
renderLanguageSwitch();

async function bridgeReady(){
  TRANSCRIBER.bridgeReady = true;
  try {
    const language = await appCall("get_ui_language");
    if (language.ok && language.language !== UI_LANG){
      await switchUiLanguage(language.language, {remember: false});
    }
  } catch (_error) {}
  try {
    const settings = await appCall("settings");
    if (settings.ok) $("researcherName").value = settings.researcher || "";
  } catch (_error) {}
  renderTranscriber();
  pollTranscription();
  void loadLastStudy();
  try {
    await window.pywebview.api.mark_interface_ready();
  } catch (_error) {
    // If the window has already been shown by the fallback route, the interface still works.
  }
}

/* pywebview announces its bridge once, and it may do so before this module
   has run: modules run later than the script in the page used to. The
   window stays hidden until the page says it is ready, so a missed
   announcement is a program that never appears. */
if (window.pywebview && typeof window.pywebview.api.mark_interface_ready === "function"){
  void bridgeReady();
} else {
  window.addEventListener("pywebviewready", bridgeReady, {once: true});
}

$("anonTurns").addEventListener("click", event => {
  const mark = event.target.closest(".ent");
  if (!mark || anonSelection()) return;   // dragging over a mark selects text, it does not open it
  selectInAnon(mark.dataset.entity ? {entity:Number(mark.dataset.entity)} : {open:mark.dataset.open});
});
$("anonTurns").addEventListener("keydown", event => {
  if (event.key !== "Enter" && event.key !== " ") return;
  const mark = event.target.closest(".ent");
  if (!mark) return;
  event.preventDefault();
  selectInAnon(mark.dataset.entity ? {entity:Number(mark.dataset.entity)} : {open:mark.dataset.open});
});
$("keyList").addEventListener("click", event => {
  const row = event.target.closest("[data-entity]");
  if (row) selectInAnon({entity:Number(row.dataset.entity)});
});
$("speakerRoles").addEventListener("change", event => {
  const input = event.target.closest("[data-speaker]");
  if (!input) return;
  void anonAct(revision => appCall(
    "interview_name_speaker", revision, Number(input.dataset.speaker), input.value.trim()));
});

document.addEventListener("selectionchange", () => {
  if (!$("anonymizerView").hidden) $("btnAdd").disabled = !anonSelection();
});

$("anonTurns").addEventListener("contextmenu", event => {
  if (!anonSelection()) return;          // nothing to mark: the ordinary menu
  event.preventDefault();
  const menu = $("anonMenu");
  menu.innerHTML = `<div class="anon-menu-head">${tr("hand.head")}</div>` +
    Object.keys(CATEGORY_NAMES).map(category =>
      `<button type="button" data-hand="${category}">${esc(categoryName(category))}</button>`).join("");
  menu.hidden = false;
  const menuWidth = menu.offsetWidth, menuHeight = menu.offsetHeight;
  menu.style.left = Math.min(event.clientX, window.innerWidth - menuWidth - 8) + "px";
  menu.style.top = Math.min(event.clientY, window.innerHeight - menuHeight - 8) + "px";
  menu.querySelectorAll("[data-hand]").forEach(button => {
    button.onclick = () => {
      hideAnonMenu();
      void markSelection(button.dataset.hand);
    };
  });
});

document.addEventListener("mousedown", event => {
  if (!$("anonMenu").contains(event.target)) hideAnonMenu();
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape") hideAnonMenu();
});

$("btnAdd").onclick = () => void markSelection("other");
$("btnUndoAnon").onclick = () => { void undoAnon(); };

/* The anonymized text is written by the application, from the decisions it
   holds. It refuses while a finding is undecided. */
$("btnSaveTxt").onclick = async () => {
  const result = await appCall("save_anonymized_text");
  if (!result.ok && result.error) alert(result.error);
};

$("btnSaveKey").onclick = async () => {
  const password = await askPassword();
  if (!password) return;
  try {
    /* The application writes the key from the decisions it holds, and only
       as an archive under this password. */
    const result = await appCall("save_key_archive", password);
    if (!result.ok) throw new Error(result.error || tr("error.save_key"));
  } catch (error){
    alert(error.message || String(error));
  }
};

$("btnSendToTeam").onclick = async () => {
  const button = $("btnSendToTeam");
  button.disabled = true;
  try {
    const reply = await appCall("export_interview");
    if (!reply.ok) throw new Error(reply.error || tr("error.export"));
    /* The program only puts the file into the folder. It is sent by a script
       that the lead put there too: the network is not its business. */
    alert(
      tr("export.done", {name: reply.name, turns: reply.turns}) + "\n\n" +
      (reply.inbox
        ? tr("export.inbox")
        : tr("export.in_folder"))
    );
  } catch (error){
    alert(error.message || String(error));
  } finally {
    button.disabled = false;
  }
};

/* Two is the usual case for an interview, and that's the number the program starts with.

   The selected attribute in the markup isn't enough for this: the browser remembers what
   was chosen last time and restores the choice by the row number in the
   list. When «1 человек» ("1 person") appeared at the top, the old number came to mean
   a different count, and the program silently started with one voice. */
$("speakerCount").value = "2";

renderAnon();
renderSetup();
renderTranscriber();
