/* The interface language switch. */

import {$, esc} from "./dom.js";
import {appCall} from "./client.js";
import {renderResumePrompt, renderStudy, renderStudyWords, renderTranscriber} from "./session.js";
import {PROOF} from "./transcript.js";
import {renderProofTurns} from "./turn.js";
import {renderPlayerState} from "./player.js";
import {
  bindTopicTitles,
  renderProofIssues,
  renderProofStatus,
  renderProofSummary,
  renderProofTopics,
  runProofreading
} from "./proofreading.js";
import {renderAnon, renderSetup} from "./anonymization.js";

/* Everything drawn by JS is drawn again in the new language. Messages that
   came from Python (errors, proofreading remarks) keep their language until
   they are fetched again: Python switches at the same moment. */
export function renderLanguageSwitch(){
  $("uiLanguage").innerHTML = Object.keys(I18N).map(code =>
    `<option value="${code}" ${code === UI_LANG ? "selected" : ""}>${esc(I18N[code]["language.self"])}</option>`
  ).join("");
}

function rerenderForLanguage(){
  applyStaticText();
  renderLanguageSwitch();
  const views = [
    renderStudy, renderTranscriber, renderSetup, renderAnon, renderResumePrompt,
    renderStudyWords, renderPlayerState
  ];
  if (PROOF.turns.length){
    views.push(renderProofStatus, renderProofIssues, renderProofTopics, renderProofSummary,
               () => { renderProofTurns(); bindTopicTitles(); });
  }
  for (const render of views){
    try { render(); } catch (error) { console.error(error); }
  }
}

/* Proofreading remarks are written by Python. After a switch only their
   wording is fetched again: issue ids are stable, so the review position,
   drafts and decisions stay as they were (runProofreading would reset them). */
async function refreshProofMessages(){
  if (!PROOF.turns.length || PROOF.loading || PROOF.dirty) return;
  await runProofreading(true);
}

export async function switchUiLanguage(code, {remember = true} = {}){
  if (!Object.prototype.hasOwnProperty.call(I18N, code)) return;
  if (code !== UI_LANG){
    UI_LANG = code;
    rerenderForLanguage();
  }
  if (!remember) return;
  try {
    const reply = await appCall("set_ui_language", code);
    if (!reply.ok) console.error(reply.error);
    else void refreshProofMessages();
  } catch (_error) {
    // Without the bridge the choice lasts until the window closes.
  }
}
