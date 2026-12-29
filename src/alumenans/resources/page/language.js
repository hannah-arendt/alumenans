/* The interface language switch. */

import {$, esc} from "./dom.js";
import {app} from "./client.js";
import {renderSession, renderStudyWords} from "./session.js";
import {renderExport} from "./export.js";
import {PROOF} from "./transcript.js";
import {renderProofTurns} from "./turn.js";
import {renderPlayerState} from "./player.js";
import {bindTopicTitles, renderProofStatus, renderProofTopics, renderSpeakerNames} from "./proofreading.js";
import {renderAnon} from "./anonymization.js";
import {renderSearch} from "./search.js";

/* Everything drawn by JS is drawn again in the new language. Messages that
   came from Python (errors) keep their language until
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
    renderSession, renderAnon, renderStudyWords, renderPlayerState, renderExport, renderSearch
  ];
  if (PROOF.turns.length){
    views.push(renderProofStatus, renderProofTopics, renderSpeakerNames,
               () => { renderProofTurns(); bindTopicTitles(); });
  }
  for (const render of views){
    try { render(); } catch (error) { console.error(error); }
  }
}

export async function switchUiLanguage(code, {remember = true} = {}){
  if (!Object.prototype.hasOwnProperty.call(I18N, code)) return;
  if (code !== UI_LANG){
    UI_LANG = code;
    rerenderForLanguage();
  }
  if (!remember) return;
  try {
    await app.set_ui_language(code);
  } catch (_error) {
    // Without the bridge the choice lasts until the window closes.
  }
}
