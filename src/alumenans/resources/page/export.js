/* The export tab: what is saved of the interview for others. */

import {$, esc} from "./dom.js";
import {app} from "./client.js";
import {switchMode} from "./tabs.js";
import {SESSION, deleteInterview} from "./session.js";
import {saveTyping} from "./turn.js";
import {ANON, searchPersonalData} from "./anonymization.js";

/* What the application last said of the export: the name the saved files
   carry, the words of it that give away what the interview masks, and
   what was saved, if anything. */
export const EXPORT = {info:null, error:"", naming:null};

export async function openExport(){
  await saveTyping();   // what was being typed is saved first
  if (!switchMode("export")) return;
  renderExport();
  // Whether everything found was decided is said of the text as it stands.
  if (!ANON.view) await searchPersonalData();
  await said(() => app.interview_export());
}

/* Asks the application for something of the export, and draws what it
   answers; what goes wrong is said by the tab. */
async function said(what){
  EXPORT.error = "";
  try {
    EXPORT.info = (await what()).export;
  } catch (error){
    EXPORT.error = error.message || tr("export.try_again");
  }
  renderExport();
}

export function renderExport(){
  const info = EXPORT.info;
  const groups = ANON.view ? ANON.view.groups : null;
  const gate = $("exportGate");
  let decided = false;
  if (ANON.error){
    gate.className = "export-gate bad";
    gate.textContent = ANON.error;
  } else if (!groups){
    gate.className = "export-gate busy";
    gate.innerHTML = `<span class="spin"></span>${tr("export.checking")}`;
  } else {
    const left = groups.reduce((sum, group) => sum + group.occurrences.filter(item => !item.fixed).length, 0);
    decided = !left;
    gate.className = `export-gate ${decided ? "open" : "bad"}`;
    gate.innerHTML = decided
      ? tr("export.decided", {
          masked: groups.filter(group => group.decision === "masked").length,
          visible: groups.filter(group => group.decision === "visible").length
        })
      : `${trn("export.undecided", left)} <button type="button" class="quiet" data-back>${tr("export.back")}</button>`;
  }
  const field = $("exportName");
  if (field !== document.activeElement) field.value = info ? info.name : "";
  const leaks = info ? info.leaks : [];
  $("exportLeak").hidden = !leaks.length;
  $("exportLeak").textContent = tr("export.leak", {words: leaks.join(", ")});
  $("btnSaveText").disabled = !decided || !info;
  const saved = info && info.saved;
  $("exportSaved").textContent = !saved ? tr("export.never_saved") : [
    tr("export.saved", {
      file: saved.file,
      when: new Date(saved.at * 1000).toLocaleString(UI_LOCALE(), {dateStyle:"medium", timeStyle:"short"})
    }),
    saved.current ? "" : tr("export.changed_since")
  ].filter(Boolean).join(" ");
  $("exportSaved").classList.toggle("stale", !!saved && !saved.current);
  $("exportError").textContent = EXPORT.error;
}

export function nameForExport(name){
  EXPORT.naming = said(() => app.interview_set_export_name(name));
  return EXPORT.naming;
}

/* A name typed just before the click is said first: the field says it
   when it is left, which the click on the button is, and the text must
   not be saved under the name it replaces. */
export async function saveText(){
  await EXPORT.naming;
  return said(() => app.interview_save_text());
}

/* Deleting the interview's file, once what was wanted of it is saved. */
export function forgetOriginal(){
  const line = SESSION.study && SESSION.study.interviews.find(item => item.project === SESSION.view.interview);
  if (line) return deleteInterview(line.key);
}
