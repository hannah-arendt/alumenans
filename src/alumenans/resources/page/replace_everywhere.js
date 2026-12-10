/* Replacing a wording throughout the text. */

import {$, esc} from "./dom.js";
import {appCall} from "./client.js";
import {EDITS, PROOF, sendEdit} from "./transcript.js";
import {keepingScroll} from "./player.js";
import {renderProof} from "./proofreading.js";

/* The model hears one name in different ways: Морем, Марем, Морен, Морел. Fixing
   them one by one is an hour's work. But replacing blindly isn't allowed either: the
   same similarity catches «морем» ("by sea") in its literal sense. So the program only
   collects similar forms and shows each with its context, and the person
   decides — form by form, not for the whole list at once. */
const BATCH_MINIMUM = 0.62;   // below this, a form isn't even shown
const BATCH_CONFIDENT = 0.74; // above this, it is ticked right away

function batchKey(value){
  return String(value || "").toLowerCase().replace(/ё/g, "е")
    .replace(/[^a-zа-я0-9\s-]/g, "").replace(/\s+/g, " ").trim();
}

function editDistance(left, right){
  if (left === right) return 0;
  let previous = Array.from({length:right.length + 1}, (_, index) => index);
  for (let row = 1; row <= left.length; row++){
    const current = [row];
    for (let column = 1; column <= right.length; column++){
      current.push(Math.min(
        previous[column] + 1,
        current[column - 1] + 1,
        previous[column - 1] + (left[row - 1] === right[column - 1] ? 0 : 1)
      ));
    }
    previous = current;
  }
  return previous[right.length];
}

function formSimilarity(left, right){
  const a = batchKey(left), b = batchKey(right);
  if (!a || !b) return 0;
  const ratio = Math.min(a.length, b.length) / Math.max(a.length, b.length);
  if (ratio < 0.5) return 0;
  return 1 - editDistance(a, b) / Math.max(a.length, b.length);
}

function startsCapital(value){
  const first = String(value || "")[0] || "";
  return first !== first.toLocaleLowerCase("ru")
    && first === first.toLocaleUpperCase("ru");
}

/* A word without the punctuation at its edges, and that punctuation. */
function wordParts(text){
  const [, before, core, after] = /^([^\p{L}\p{N}]*)(.*?)([^\p{L}\p{N}]*)$/u.exec(text);
  return {before, core, after};
}

function collectSimilarForms(fragment){
  const size = Math.max(1, (String(fragment).trim().split(/\s+/) || []).length);
  const target = batchKey(fragment);
  if (target.length < 4) return [];
  const named = startsCapital(fragment);
  const groups = new Map();
  PROOF.turns.forEach(turn => {
    const parts = turn.words.map(word => wordParts(word.text));
    for (let index = 0; index + size <= parts.length; index++){
      const run = parts.slice(index, index + size);
      // Inside a name of several words there is no punctuation: otherwise a
      // piece across a comma or a full stop gets into the finding.
      if (run.some((part, order) => !part.core
          || (order > 0 && part.before) || (order < size - 1 && part.after))) continue;
      const piece = run.map(part => part.core).join(" ");
      const score = formSimilarity(piece, fragment);
      if (score < BATCH_MINIMUM) continue;
      if (batchKey(piece)[0] !== target[0]) continue;
      if (!groups.has(piece)){
        // A name is written with a capital letter. If the word being checked is a proper
        // noun and the finding is lowercase, it is most likely a different word altogether:
        // «Морем» versus «плыли морем» ("sailed by sea"). We show it but don't tick it.
        const sameCase = !named || startsCapital(piece);
        const texts = turn.words.map(word => word.text);
        groups.set(piece, {
          form:piece,
          score,
          named,
          sameCase,
          known:false,
          checked:sameCase && score >= BATCH_CONFIDENT,
          places:[],
          sample:"…" + texts.slice(Math.max(0, index - 5), index).join(" ")
            + " «" + piece + "» " + texts.slice(index + size, index + size + 5).join(" ") + "…"
        });
      }
      groups.get(piece).places.push({
        span:[turn.words[index].id, turn.words[index + size - 1].id],
        before:run[0].before,
        after:run[size - 1].after
      });
    }
  });
  return [...groups.values()].sort(
    (left, right) => right.score - left.score || right.places.length - left.places.length
  );
}

export function openProofBatch(issue){
  const input = $("proofReplacementInput");
  const replacement = (input ? input.value : (issue.suggestion || "")).trim();
  if (!replacement){
    if (input){
      input.setCustomValidity(tr("proof.enter_spelling"));
      input.reportValidity();
      input.setCustomValidity("");
    }
    return;
  }
  PROOF.batch = {
    issueId:issue.id,
    fragment:issue.text,
    replacement,
    groups:collectSimilarForms(issue.text)
  };
  renderProofBatch();
  void markKnownForms(PROOF.batch);
}

/* We ask the dictionary of the study's language whether a similar finding
   is an ordinary word */
async function markKnownForms(batch){
  if (!batch || !batch.groups.length) return;
  const single = batch.groups.filter(group => !/\s/.test(group.form));
  if (!single.length) return;
  try {
    const payload = await window.pywebview.api.known_words(single.map(group => group.form));
    const known = payload.known || {};
    let changed = false;
    for (const group of single){
      if (!known[group.form]) continue;
      group.known = true;
      // A capitalised finding in the middle of a sentence is almost certainly
      // a name, even if such a letter sequence is in the dictionary: «Морен»
      // exists as a form of the word «морена» ("moraine"), but here it's clearly a name.
      if (group.named && startsCapital(group.form)) continue;
      if (group.checked){
        group.checked = false;
        changed = true;
      }
    }
    if (PROOF.batch === batch && (changed || single.some(item => item.known))){
      renderProofBatch();
    }
  } catch (error){
    // The dictionary is unavailable — the case rule remains, and it's already applied.
  }
}

export function batchSelectedCount(){
  if (!PROOF.batch) return 0;
  return PROOF.batch.groups
    .filter(group => group.checked)
    .reduce((total, group) => total + group.places.length, 0);
}

export function renderProofBatch(){
  const holder = $("proofBatch");
  if (!holder) return;
  const batch = PROOF.batch;
  if (!batch || batch.issueId !== PROOF.activeIssueId){
    holder.innerHTML = "";
    return;
  }
  if (!batch.groups.length){
    holder.innerHTML =
      `<div class="proof-batch"><div class="proof-batch-empty">
        ${tr("proof.no_similar")}
      </div></div>`;
    return;
  }
  const selected = batchSelectedCount();
  holder.innerHTML = `
    <div class="proof-batch">
      <div class="proof-batch-head">
        ${tr("proof.batch_head", {replacement: esc(batch.replacement)})}
      </div>
      <div class="proof-batch-list">
        ${batch.groups.map((group, index) => `
          <label class="proof-batch-row ${group.checked ? "on" : ""}">
            <input type="checkbox" data-batch-index="${index}"
                   ${group.checked ? "checked" : ""}>
            <span class="proof-batch-form">${esc(group.form)}</span>
            <span class="proof-batch-count">${group.places.length}</span>
            ${group.known
              ? `<span class="proof-batch-warn">${tr("proof.in_dictionary")}</span>`
              : !group.sameCase
                ? `<span class="proof-batch-warn">${tr("proof.lowercase")}</span>`
                : ""}
            <span class="proof-batch-sample">${esc(group.sample)}</span>
          </label>`).join("")}
      </div>
      <div class="proof-batch-actions">
        <button data-batch-action="cancel">${tr("common.cancel")}</button>
        <button class="primary" data-batch-action="apply" ${selected ? "" : "disabled"}>
          ${tr("proof.replace_checked", {n: selected})}
        </button>
      </div>
    </div>`;
}

export async function applyProofBatch(){
  const batch = PROOF.batch;
  if (!batch) return;
  const replacements = [];
  for (const group of batch.groups){
    if (!group.checked) continue;
    let replacement = batch.replacement;
    if (group.form[0] === group.form[0].toLocaleUpperCase("ru")
        && group.form[0] !== group.form[0].toLocaleLowerCase("ru")){
      replacement = replacement[0].toLocaleUpperCase("ru") + replacement.slice(1);
    }
    for (const place of group.places){
      replacements.push([place.span, place.before + replacement + place.after]);
    }
  }
  if (!replacements.length) return;
  await EDITS;   // what was being typed is saved first
  const reply = await sendEdit(
    revision => appCall("interview_replace", revision, replacements));
  if (reply.ok){
    PROOF.batch = null;
  }
  keepingScroll(renderProof);
}
