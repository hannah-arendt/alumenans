/* The anonymization tab. */

import {$, esc, escAttr} from "./dom.js";
import {appCall} from "./client.js";
import {switchMode} from "./tabs.js";
import {PROJECT, STUDY} from "./session.js";
import {EDITS, PROOF, sendEdit, undoIn} from "./transcript.js";
import {turnArticle} from "./turn.js";
import {syncProofGuide, syncProofNotes} from "./proofreading.js";

const CATS = {
  person : {get name(){ return tr("cat.person"); }, color:"var(--person)"},
  org    : {get name(){ return tr("cat.org"); }, color:"var(--org)"},
  place  : {get name(){ return tr("cat.place"); }, color:"var(--place)"},
  contact: {get name(){ return tr("cat.contact"); }, color:"var(--contact)"},
  age    : {get name(){ return tr("cat.age"); }, color:"var(--age)"},
  birth  : {get name(){ return tr("cat.birth"); }, color:"var(--date)"},
  other  : {get name(){ return tr("cat.other"); }, color:"var(--other)"}
};

/* The tab shows the open interview. What was found in it, what the person
   decided and what is suggested come from the application with every
   reply; the page draws them and sends back what the person does. */
export const ANON = {
  view:null,           // what the application last sent; null until this text was searched
  scanning:false,
  error:"",
  selected:null,       // {open:"first-last"} for a suggestion, {entity:id} for an entity
  unticked:new Set(),  // places of the selected suggestion that are left out
  category:"",         // a category chosen on a suggestion's card
  asNew:false,         // "this is not the entity that was suggested"
  focusCard:false,     // the card was just opened: put the caret into it
};

/* The categories a person can choose, with the name of each. */
export const CATEGORY_NAMES = {
  "person":"hand.person", "org":"hand.org", "place:country":"hand.country",
  "place:region":"hand.region", "place:city":"hand.city", "place:district":"hand.district",
  "place:address":"hand.address", "contact":"hand.contact", "age":"cat.age",
  "birth":"cat.birth", "other":"cat.other"
};
export const categoryName = category => tr(CATEGORY_NAMES[category] || "cat.place");
const baseCategory = category => {
  const base = String(category || "").split(":")[0];
  return CATS[base] ? base : "other";
};
const spanKey = span => span[0] + "-" + span[1];
const withoutEdges = text => text.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, "");

/* Where each word is: its turn and its place in the turn. */
function wordPlaces(){
  const places = new Map();
  PROOF.turns.forEach((turn, turnIndex) => {
    turn.words.forEach((word, wordIndex) => places.set(word.id, [turnIndex, wordIndex]));
  });
  return places;
}

/* A run of words, with the six words on either side of it. */
function inContext(places, span){
  const first = places.get(span[0]);
  const last = places.get(span[1]);
  if (!first || !last || first[0] !== last[0]) return {before:"", text:"", after:""};
  const words = PROOF.turns[first[0]].words.map(word => word.text);
  return {
    before:words.slice(Math.max(0, first[1] - 6), first[1]).join(" "),
    text:words.slice(first[1], last[1] + 1).join(" "),
    after:words.slice(last[1] + 1, last[1] + 7).join(" ")
  };
}

function selectedSuggestion(){
  const view = ANON.view;
  if (!view || !ANON.selected || !ANON.selected.open) return null;
  return view.suggestions.find(
    suggestion => suggestion.spans.some(span => spanKey(span) === ANON.selected.open)
  ) || null;
}

function selectedEntity(){
  const view = ANON.view;
  if (!view || !ANON.selected || ANON.selected.entity == null) return null;
  return view.entities.find(entity => entity.id === ANON.selected.entity) || null;
}

export function selectInAnon(selection){
  ANON.selected = selection;
  ANON.unticked.clear();
  ANON.category = "";
  ANON.asNew = false;
  ANON.focusCard = true;
  renderAnon();
}

/* The next suggestion to decide: the one that now stands where the last
   one stood, or the first. */
function selectNextOpen(from){
  const suggestions = ANON.view ? ANON.view.suggestions : [];
  const next = suggestions[from] || suggestions[0];
  selectInAnon(next ? {open:spanKey(next.spans[0])} : null);
  if (next){
    const mark = document.querySelector(`#anonTurns [data-open="${spanKey(next.spans[0])}"]`);
    if (mark) mark.scrollIntoView({block:"center", behavior:"smooth"});
  }
}

/* A turn's words with what is known about them: a masked mention shows
   its pseudonym, a mention left visible and an open finding show the words. */
function anonTurnHtml(turn, marks, active){
  let html = "";
  for (let index = 0; index < turn.words.length;){
    const mark = marks.get(turn.words[index].id);
    let end = index + 1;
    while (mark && end < turn.words.length && marks.get(turn.words[end].id) === mark) end++;
    const words = turn.words.slice(index, end);
    const plain = words.map(
      word => `<span class="aw" data-w="${word.id}">${esc(word.text)}</span>`
    ).join(" ");
    if (index) html += " ";
    if (!mark){
      html += plain;
    } else if (mark.mention){
      const mention = mark.mention;
      const classes = ["ent", mention.shown ? "done" : "kept"];
      if (active.entity === mention.entity) classes.push("active");
      html += `<span class="${classes.join(" ")}" data-cat="${baseCategory(mark.category)}"` +
        ` data-entity="${mention.entity}" data-first="${words[0].id}"` +
        ` data-last="${words[words.length - 1].id}" tabindex="0">` +
        `${mention.shown ? esc(mention.shown) : plain}</span>`;
    } else {
      const key = spanKey(mark.open.span);
      const classes = ["ent"];
      if (active.open.has(key)) classes.push("active");
      html += `<span class="${classes.join(" ")}" data-cat="${baseCategory(mark.category)}"` +
        ` data-open="${key}" tabindex="0">${plain}</span>`;
    }
    index = end;
  }
  return html;
}

function renderAnonText(){
  const box = $("anonTurns");
  if (!PROOF.turns.length){
    box.innerHTML = `<div class="empty">${tr("anon.open_hint")}</div>`;
    return;
  }
  const view = ANON.view;
  const places = wordPlaces();
  const marks = new Map();   // word id -> the finding or mention it is part of
  const mark = (span, what) => {
    const first = places.get(span[0]);
    const last = places.get(span[1]);
    if (!first || !last || first[0] !== last[0]) return;
    for (const word of PROOF.turns[first[0]].words.slice(first[1], last[1] + 1)){
      marks.set(word.id, what);
    }
  };
  if (view){
    const categories = new Map(view.entities.map(entity => [entity.id, entity.category]));
    for (const finding of view.open) mark(finding.span, {open:finding, category:finding.category});
    for (const mention of view.mentions){
      mark(mention.span, {mention, category:categories.get(mention.entity)});
    }
  }
  const suggestion = selectedSuggestion();
  const active = {
    entity:ANON.selected && ANON.selected.entity != null ? ANON.selected.entity : null,
    open:new Set(suggestion ? suggestion.spans.map(spanKey) : [])
  };
  box.innerHTML = PROOF.turns.map((turn, index) => turnArticle(turn, index, {
    label:PROOF.labels.get(turn.speaker) || tr("speaker.n", {n: turn.speaker}),
    html:anonTurnHtml(turn, marks, active)
  })).join("");
}

function renderAnonCats(){
  const counts = {};
  const view = ANON.view;
  if (view){
    const categories = new Map(view.entities.map(entity => [entity.id, entity.category]));
    const count = category => {
      const base = baseCategory(category);
      counts[base] = (counts[base] || 0) + 1;
    };
    view.open.forEach(finding => count(finding.category));
    view.mentions.forEach(mention => count(categories.get(mention.entity)));
  }
  $("cats").innerHTML = Object.entries(CATS).map(([key, category]) =>
    `<div class="cat-row">
       <span class="swatch" style="background:${category.color}"></span>
       <span class="cat-name">${category.name}</span>
       <span class="cat-num">${counts[key] || 0}</span>
     </div>`).join("");
}

function categoryButtons(chosen){
  return `<div class="recat">${Object.keys(CATEGORY_NAMES).map(category =>
    `<button data-recat="${category}" class="${category === chosen ? "on" : ""}">${
      categoryName(category)}</button>`).join("")}</div>`;
}

function renderAnonCard(){
  const box = $("editor");
  const view = ANON.view;
  const suggestion = selectedSuggestion();
  const entity = selectedEntity();
  if (!suggestion && !entity){
    const hint = !PROOF.turns.length ? "anon.open_hint"
      : view && !view.suggestions.length ? "anon.all_done" : "anon.click_hint";
    box.innerHTML = `<div class="empty">${tr(hint)}</div>`;
    return;
  }
  if (suggestion) renderSuggestionCard(box, view, suggestion);
  else renderEntityCard(box, view, entity);
  ANON.focusCard = false;
}

/* A suggestion: open findings that seem to name one thing. The person
   says what it is. Each place has a tick, for namesakes: an unticked
   place is left out of the decision and stays open. */
function renderSuggestionCard(box, view, suggestion){
  const places = wordPlaces();
  const target = ANON.asNew ? null
    : view.entities.find(entity => entity.id === suggestion.entity) || null;
  const category = ANON.category || suggestion.category;
  const pseudonym = !ANON.category && suggestion.entity === null
    ? suggestion.pseudonym : view.pseudonyms[category] || "";
  const forms = [...new Set(
    suggestion.spans.map(span => withoutEdges(inContext(places, span).text))
  )];
  const rows = suggestion.spans.length < 2 ? "" : suggestion.spans.map(span => {
    const place = inContext(places, span);
    const off = ANON.unticked.has(spanKey(span));
    return `<label class="occurrence${off ? " off" : ""}">
      <input type="checkbox" data-place="${spanKey(span)}" ${off ? "" : "checked"}>
      <span class="occurrence-text">…${esc(place.before)} <b>${esc(place.text)}</b> ${esc(place.after)}…</span>
    </label>`;
  }).join("");
  const ticked = () => suggestion.spans.filter(span => !ANON.unticked.has(spanKey(span)));
  box.innerHTML = `
    <div class="card">
      <p class="orig">${esc(forms[0])}</p>
      <p class="meta">${categoryName(target ? target.category : category)} · ${
        tr("anon.occurrences", {n: suggestion.spans.length})}</p>
      ${forms.length > 1 ? `<div class="forms">${forms.map(esc).join(" · ")}</div>` : ""}
      ${rows ? `<div class="occurrences">
        <div class="occurrences-head">${tr("anon.where_replace",
          {n: ticked().length, total: suggestion.spans.length})}</div>${rows}</div>` : ""}
      ${target ? `<p class="same-as">${tr("anon.same_entity", {
          name: esc(target.wordings[0] || ""),
          pseudonym: esc(target.pseudonym || tr("anon.visible"))})}
        <button id="doOther">${tr("anon.other_entity")}</button></p>`
        : categoryButtons(category) +
          `<input type="text" id="pseudo" value="${escAttr(pseudonym)}" spellcheck="false">`}
      <div class="card-actions">
        <button class="primary" id="doReplace">${
          tr(target ? "anon.accept_same" : "anon.replace_all")}</button>
        ${target ? "" : `<button id="doKeep">${tr("anon.leave_visible")}</button>`}
        <button id="doSkip">${tr("anon.not_pd")}</button>
      </div>
      <p class="hint">${tr(target ? "anon.keys_hint_same" : "anon.keys_hint")}</p>
    </div>`;

  const input = $("pseudo");
  const accept = masked => anonAct(revision => appCall(
    "interview_accept", revision, ticked(), target ? target.id : null, category,
    masked && input ? input.value.trim() : null));
  const dismiss = () => anonAct(
    revision => appCall("interview_dismiss", revision, ticked(), "personal_data"));
  $("doReplace").onclick = () => accept(true);
  $("doSkip").onclick = dismiss;
  if (target){
    $("doOther").onclick = () => { ANON.asNew = true; ANON.focusCard = true; renderAnonCard(); };
  } else {
    $("doKeep").onclick = () => accept(false);
  }
  box.querySelector(".card").onkeydown = event => {
    const onDefault = event.target === input || event.target.id === "doReplace";
    if (event.key === "Enter" && onDefault){ event.preventDefault(); accept(true); }
    if (event.key === "Escape" && !target){ event.preventDefault(); accept(false); }
    if (event.key === "Tab"){
      event.preventDefault();
      selectNextOpen(view.suggestions.indexOf(suggestion) + 1);
    }
  };
  box.querySelectorAll("[data-recat]").forEach(button => {
    button.onclick = () => {
      ANON.category = button.dataset.recat;
      ANON.focusCard = true;
      renderAnonCard();
    };
  });
  box.querySelectorAll("[data-place]").forEach(checkbox => {
    checkbox.onchange = () => {
      if (checkbox.checked) ANON.unticked.delete(checkbox.dataset.place);
      else ANON.unticked.add(checkbox.dataset.place);
      renderAnonCard();
    };
  });
  if (ANON.focusCard){
    if (input){ input.focus(); input.select(); }
    else $("doReplace").focus();
  }
}

/* An entity: a person, an organization or a place that is mentioned in
   the text or is one of the speakers. Its category and pseudonym can be
   changed, a place can be taken away from it, and it can be said to be
   the same as another entity. */
function renderEntityCard(box, view, entity){
  const places = wordPlaces();
  const mentions = view.mentions.filter(mention => mention.entity === entity.id);
  const others = view.entities.filter(other => other.id !== entity.id);
  box.innerHTML = `
    <div class="card">
      <p class="orig">${esc(entity.wordings[0] || "")}</p>
      <p class="meta">${categoryName(entity.category)} · ${
        tr("anon.occurrences", {n: entity.mentions})}</p>
      ${entity.wordings.length > 1
        ? `<div class="forms">${entity.wordings.map(esc).join(" · ")}</div>` : ""}
      ${mentions.length ? `<div class="occurrences">${mentions.map(mention => {
          const place = inContext(places, mention.span);
          return `<div class="occurrence">
            <button class="occurrence-remove" data-remove="${spanKey(mention.span)}"
                    title="${escAttr(tr("anon.remove_mention"))}">×</button>
            <span class="occurrence-text">…${esc(place.before)} <b>${esc(place.text)}</b> ${esc(place.after)}…</span>
          </div>`;
        }).join("")}</div>` : ""}
      ${categoryButtons(entity.category)}
      <input type="text" id="pseudo" value="${escAttr(entity.pseudonym || "")}"
             placeholder="${escAttr(tr("anon.visible_hint"))}" spellcheck="false">
      ${others.length ? `<select id="sameAs">
          <option value="">${tr("anon.same_as")}</option>
          ${others.map(other => `<option value="${other.id}">${esc(other.wordings[0] || "")} → ${
            esc(other.pseudonym || tr("anon.visible"))}</option>`).join("")}
        </select>` : ""}
    </div>`;

  const input = $("pseudo");
  input.onchange = () => {
    if (input.value.trim() === (entity.pseudonym || "")) return;
    void anonAct(revision => appCall(
      "interview_set_pseudonym", revision, entity.id, input.value.trim()));
  };
  box.querySelectorAll("[data-recat]").forEach(button => {
    button.onclick = () => anonAct(revision => appCall(
      "interview_set_category", revision, entity.id, button.dataset.recat));
  });
  box.querySelectorAll("[data-remove]").forEach(button => {
    button.onclick = () => anonAct(revision => appCall(
      "interview_remove_mention", revision, button.dataset.remove.split("-").map(Number)));
  });
  if ($("sameAs")){
    $("sameAs").onchange = async () => {
      const into = Number($("sameAs").value);
      if (!into) return;
      const reply = await anonAct(
        revision => appCall("interview_join_entities", revision, entity.id, into));
      if (reply.ok) selectInAnon({entity:into});
    };
  }
  if (ANON.focusCard){ input.focus(); input.select(); }
}

/* The registry: everyone and everything that the interview names, with
   the pseudonym or the word that it is left visible. */
function renderRegistry(){
  const entities = ANON.view ? ANON.view.entities : [];
  const chosen = ANON.selected ? ANON.selected.entity : null;
  $("keyList").innerHTML = entities.length
    ? entities.map((entity, index) =>
        `<button class="key-item${entity.id === chosen ? " active" : ""}" data-entity="${entity.id}">
          <span class="n">${String(index + 1).padStart(2, "0")}</span>
          <span class="from">${esc(entity.wordings.join(", "))}</span>
          <span class="to">${entity.pseudonym ? "→ " + esc(entity.pseudonym) : tr("anon.visible")}</span>
        </button>`).join("")
    : `<div class="key-empty">${tr("key.empty")}</div>`;
  $("btnSaveKey").disabled = !entities.some(entity => entity.pseudonym);
}

/* The speakers' real names. A name is an entity like any other: what
   stands in front of the speaker's turns is its pseudonym. */
function renderAnonSpeakers(){
  const speakers = [...new Set(PROOF.turns.map(turn => turn.speaker))].sort((a, b) => a - b);
  $("speakerBlock").hidden = !speakers.length;
  const names = new Map((ANON.view ? ANON.view.speakers : []).map(item => [item.speaker, item.name]));
  $("speakerRoles").innerHTML = speakers.map(number => `
    <label class="speaker-row">
      <span class="speaker-label">${tr("speaker.n", {n: number})}</span>
      <input type="text" data-speaker="${number}" value="${escAttr(names.get(number) || "")}"
             autocomplete="off" spellcheck="false" ${ANON.view ? "" : "disabled"}>
    </label>`).join("");
}

/* The anonymized text is the only text that leaves the program, so it
   cannot be saved while a finding is undecided. The application checks
   that too; here the button says why. */
function renderAnonProgress(){
  const view = ANON.view;
  const done = view ? view.entities.length : 0;
  const left = view ? view.suggestions.length : 0;
  $("progress").textContent = done + left
    ? tr("anon.progress", {n: done, total: done + left}) : "";
  const save = $("btnSaveTxt");
  save.disabled = !view || ANON.scanning || view.open.length > 0;
  save.title = view && view.open.length ? tr("anon.save_pending", {n: view.open.length}) : "";
  $("btnSendToTeam").disabled = !PROJECT.ready || !view;
  $("btnSendToTeam").hidden = !STUDY.team;
  $("btnAdd").disabled = !anonSelection();
  $("btnUndoAnon").disabled = !PROOF.canUndo;
}

/* While the search is running, this must be visible: otherwise a person
   will think everything was found. */
function renderScan(){
  const bar = $("scan");
  if (!PROOF.turns.length){ bar.className = "scan"; bar.innerHTML = ""; return; }
  if (ANON.error){
    bar.className = "scan busy";
    bar.innerHTML = `<b>${esc(ANON.error)}</b>`;
  } else if (SETUP.stage !== "done" && SETUP.stage !== "failed"){
    bar.className = "scan busy";
    bar.innerHTML = `<span class="spin"></span><b>${tr("scan.preparing")}</b>
      <span class="scan-note">${tr("scan.preparing_note")}</span>`;
  } else if (ANON.scanning || !ANON.view){
    bar.className = "scan busy";
    bar.innerHTML = `<span class="spin"></span><b>${tr("scan.running")}</b>
      <span class="scan-note">${tr("scan.running_note")}</span>`;
  } else {
    bar.className = "scan done";
    bar.innerHTML = `<span class="tick">✓</span><b>${tr("scan.done")}</b>
      <span class="scan-note">${tr("scan.found",
        {n: ANON.view.open.length + ANON.view.mentions.length})}</span>`;
  }
}

export function renderAnon(){
  $("srcName").textContent = PROOF.sourceName || "";
  renderAnonText();
  renderAnonCats();
  renderAnonCard();
  renderRegistry();
  renderAnonSpeakers();
  renderAnonProgress();
  renderScan();
}

/* Asks for the text to be searched for personal data. The application
   searches only if the text changed since the last time, or if `fresh`:
   something the search depends on has changed. */
export async function searchPersonalData(fresh = false){
  if (!PROOF.turns.length || ANON.scanning) return;
  if (SETUP.stage !== "done" && SETUP.stage !== "failed") return;   // asked again once the models are there
  ANON.scanning = true;
  ANON.error = "";
  renderAnon();
  const reply = await sendEdit(() => appCall("interview_anonymization", fresh), {check:false});
  ANON.scanning = false;
  if (!reply.ok && !reply.stale) ANON.error = reply.error || tr("error.empty_reply");
  renderAnon();
}

/* One thing the person did in this tab: the application stores it and
   replies with what the tab shows now. */
export async function anonAct(call){
  const suggestion = selectedSuggestion();
  const at = suggestion ? ANON.view.suggestions.indexOf(suggestion) : -1;
  const reply = await sendEdit(call, {check:false});
  if (!reply.ok && !reply.stale && reply.error) alert(reply.error);
  if (!ANON.view){
    void searchPersonalData();
  } else if (suggestion && !selectedSuggestion()){
    selectNextOpen(at);
  } else {
    renderAnon();
  }
  return reply;
}

export async function undoAnon(){ return undoIn("anonymization", "interview_undo"); }
export async function redoAnon(){ return undoIn("anonymization", "interview_redo"); }

export const SETUP = {stage:"idle", error:null, requested:false};
export function renderSetup(){
  const ready = SETUP.stage === "done";
  const box = $("deep");
  if (ready){ box.innerHTML = ""; box.style.display = "none"; return; }
  box.style.display = "";
  const text = {
    idle:     [tr("setup.preparing"), tr("setup.idle")],
    starting: [tr("setup.preparing"), tr("setup.starting")],
    models:   [tr("setup.loading"), tr("setup.models")],
    failed:   [tr("setup.failed"), tr("setup.failed_note")]
  }[SETUP.stage] || [tr("setup.preparing"), ""];
  box.innerHTML = `<div class="setup-row"><span class="spin${SETUP.stage==="failed"?" bad":""}"></span>
      <b>${text[0]}</b></div><p>${text[1]}</p>
      ${SETUP.error ? `<p class="err">${esc(SETUP.error)}</p>` : ""}`;
}

async function pollStatus(){
  try {
    const state = await appCall("models_state");
    const was = SETUP.stage;
    SETUP.stage = state.setup || "starting";
    SETUP.error = state.error || null;
    renderSetup();
    // The models have arrived: the text can be searched now.
    const settled = SETUP.stage === "done" || SETUP.stage === "failed";
    if (was !== SETUP.stage && settled && !$("anonymizerView").hidden) void searchPersonalData();
    if (SETUP.stage !== "done" && SETUP.stage !== "failed") setTimeout(pollStatus, 800);
  } catch (e) { $("deep").style.display = "none"; }
}

export async function ensureAnonymizerReady(){
  if (SETUP.requested) return;
  SETUP.requested = true;
  SETUP.stage = "models";
  renderSetup();
  try {
    await appCall("load_detectors");
    pollStatus();
  } catch (error) {
    SETUP.stage = "done";
    renderSetup();
  }
}

export async function openAnonymizer(){
  await EDITS;   // what was being typed is saved first
  if (PROOF.turns.length){
    syncProofNotes();
    syncProofGuide();
  }
  if (!switchMode("anonymizer")) return;
  renderAnon();
  if (!ANON.view) await searchPersonalData();
}

/* Marking by hand what the program missed.
   Select with the mouse, right-click, choose what it is: the words become
   an entity of that kind, here and wherever else the same words stand.
   From then on it is like any other entity. */
/* The words the person selected in the text, as the first and the last;
   null if nothing is selected or the selection leaves one turn. */
export function anonSelection(){
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed || !selection.rangeCount) return null;
  if (!selection.toString().trim()) return null;
  const range = selection.getRangeAt(0);
  const box = $("anonTurns");
  if (!box.contains(range.commonAncestorContainer)) return null;
  const touched = [...box.querySelectorAll("[data-w], [data-first]")].filter(node => {
    const own = document.createRange();
    own.selectNodeContents(node);
    return range.compareBoundaryPoints(Range.END_TO_START, own) < 0
      && range.compareBoundaryPoints(Range.START_TO_END, own) > 0;
  });
  if (!touched.length) return null;
  const first = touched[0];
  const last = touched[touched.length - 1];
  if (first.closest(".proof-turn") !== last.closest(".proof-turn")) return null;
  return [Number(first.dataset.w || first.dataset.first), Number(last.dataset.w || last.dataset.last)];
}

export async function markSelection(category){
  const span = anonSelection();
  if (!span) return;
  window.getSelection().removeAllRanges();
  const reply = await anonAct(revision => appCall("interview_mark", revision, span, category));
  const made = reply.ok && ANON.view
    && ANON.view.mentions.find(mention => mention.span[0] === span[0]);
  if (made) selectInAnon({entity:made.entity});
}

export function hideAnonMenu(){ $("anonMenu").hidden = true; }
