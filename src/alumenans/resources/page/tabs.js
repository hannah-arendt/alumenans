/* The bar: the way to the study, the tabs of the open interview, undo and
   redo; and the hint strip under it. */

import {$} from "./dom.js";
import {app} from "./client.js";
import {SESSION} from "./session.js";
import {PROOF} from "./transcript.js";
import {PLAYER, attachProofAudio, proofAudio} from "./player.js";
import {ANON, ensureAnonymizerReady} from "./anonymization.js";
import {hasSpeaker, nextUndecided} from "./groups.js";
import {hintsFor} from "./hints.js";

/* The tabs: the study's, and the three of an interview, in the order of
   the work. Each with its view, its button, and, for a tab of an
   interview, what the application calls it; for one where steps are made
   and taken back, its number in the bar and its name. */
const MODES = {
  study:{view:"studyView", tab:"tabStudy"},
  proofreading:{view:"proofreadingView", tab:"tabProofreading", stage:"proofreading", number:1, name:"tab.proofreading"},
  anonymizer:{view:"anonymizerView", tab:"tabAnonymizer", stage:"anonymization", number:2, name:"tab.anonymizer"},
  export:{view:"exportView", tab:"tabExport", stage:"export"}
};

/* The tab that is shown. */
export function currentMode(){
  return Object.keys(MODES).find(mode => !$(MODES[mode].view).hidden);
}

export function switchMode(mode){
  // The tabs of an interview: without one there is nothing in them.
  if (mode !== "study" && !PROOF.turns.length) return false;
  for (const [name, {view, tab}] of Object.entries(MODES)){
    $(view).hidden = name !== mode;
    $(tab).classList.toggle("active", name === mode);
    $(tab).setAttribute("aria-selected", String(name === mode));
  }
  if (mode === "proofreading"){
    const recording = SESSION.view.recording;
    attachProofAudio(recording ? recording.audio_token : "", recording ? recording.parts : []);
  } else if (!proofAudio().paused){
    proofAudio().pause();
  }
  if (mode !== "study") ensureAnonymizerReady();
  /* The interview remembers the tab it is on, and opens there next time. */
  const stage = MODES[mode].stage;
  if (stage && stage !== PROOF.stage){
    PROOF.stage = stage;
    void app.interview_set_stage(stage).catch(() => {});
  }
  renderBar();
  return true;
}

/* Draws the bar from the session and the interview the page holds. Undo
   and redo are for the tabs where the step taken back can be seen. */
export function renderBar(){
  const view = SESSION.view;
  const mode = currentMode();
  const open = view.state === "open" && PROOF.turns.length > 0;
  $("tabStudy").textContent = view.study ? view.study.title : tr("bar.study");
  $("barInterview").hidden = $("barSteps").hidden = !open;
  const line = open && view.study.interviews.find(item => item.project === view.interview);
  $("barName").textContent = $("barName").title = line ? line.name : "";
  /* A step made in the other tab is taken back there: the button wears
     that tab's number, and the first press only goes there. */
  const here = MODES[mode].stage;
  const steps = mode === "proofreading" || mode === "anonymizer";
  $("searchField").hidden = $("searchCount").hidden = !steps;
  for (const [button, badge, tab, say] of
       [["btnUndo", "undoTab", PROOF.undo, "bar.undo"], ["btnRedo", "redoTab", PROOF.redo, "bar.redo"]]){
    const other = steps && tab && tab !== here ? Object.values(MODES).find(item => item.stage === tab) : null;
    $(button).disabled = !steps || !tab;
    $(button).title = other ? tr(say + "_elsewhere", {tab: tr(other.name)}) : tr(say);
    $(badge).hidden = !other;
    $(badge).textContent = other ? other.number : "";
  }
  drawHints();
}

/* The hint strip: the keys that do something where the person is now.
   Called wherever that changes: the tab, the focus, a menu, the selected
   group. */
export function drawHints(){
  const mode = currentMode();
  const tab = mode === "proofreading" || mode === "anonymizer" ? MODES[mode].stage : null;
  $("hints").hidden = !tab;
  if (!tab) return;
  $("proofStatus").hidden = mode !== "proofreading";
  const active = document.activeElement;
  const group = mode === "anonymizer" && ANON.view
    ? ANON.view.groups.find(item => item.key === ANON.selected) : null;
  const next = mode === "anonymizer" && ANON.view ? nextUndecided(ANON.view.groups, group ? group.at : null) : null;
  const hints = hintsFor({
    tab,
    menu: !$(mode === "proofreading" ? "proofMenu" : "anonMenu").hidden,
    search: active === $("searchField"),
    caret: !!active && !!active.closest("#proofTurns .proof-turn-text"),
    selection: !!PLAYER.loop,
    mac: /Mac/.test(navigator.platform),
    audio: PLAYER.available,
    field: !!active && active.matches(".key-pseudonym, .key-rename"),
    more: !!next && next !== group,
    group: group && {
      decided: !!group.decision,
      visible: group.decision === "visible",
      fresh: group.decision ? group.places.filter(place => !place.fixed).length : 0,
      speaker: hasSpeaker(group)
    }
  });
  const html = hints.map(hint => `<span class="hint">${tr(hint.say, {n: hint.n})}</span>`).join("");
  if ($("hintKeys").innerHTML !== html) $("hintKeys").innerHTML = html;
}
