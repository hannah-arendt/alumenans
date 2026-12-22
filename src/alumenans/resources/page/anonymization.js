/* The anonymization tab: the transcript with its chips, and the key. */

import {$, esc, escAttr, isTypingTarget} from "./dom.js";
import {app} from "./client.js";
import {drawHints, switchMode} from "./tabs.js";
import {PROGRESS, watch} from "./session.js";
import {PROOF, sendEdit, undoIn} from "./transcript.js";
import {saveTyping, turnArticle} from "./turn.js";
import {renderExport} from "./export.js";
import {hideToast, toast} from "./toast.js";
import {
  ALL_CATEGORIES,
  baseCategory,
  dropCommand,
  enterCommand,
  filedUnder,
  hasFree,
  hasSpeaker,
  lookOf,
  lookOfGroup,
  nextUndecided,
  placesByWord,
  samePseudonym,
  typedCommand
} from "./groups.js";
import {watchTurns, wordSpans, wordsBetween} from "./marks.js";

/* The tab shows the open interview. The key (the groups the interview
   names, each with its places, and what was said not to be personal data)
   comes from the application with every reply; the page draws it and
   sends back what the person does. Selecting a group is the page's own
   and saves nothing. */
export const ANON = {
  view:null,           // what the application last sent; null until this text was searched
  scanning:false,
  error:"",
  selected:null,       // the key of the selected group
  folded:new Set(["dismissed"]),   // the categories the person folded
};

/* The categories a person can choose when marking by hand, each with what
   one thing of it is called. */
const ONE_OF = {person:"hand.person", org:"hand.org", contact:"hand.contact"};
const HAND_CATEGORIES = ALL_CATEGORIES.filter(category => category.key !== "place")
  .map(category => ({key:category.key, name:ONE_OF[category.key] || category.name}));
const categoryName = category =>
  tr((ALL_CATEGORIES.find(known => known.key === filedUnder(category)) || {}).name || "cat.other");
const spanKey = span => span[0] + "-" + span[1];

const groupOf = key => (ANON.view ? ANON.view.groups : []).find(group => group.key === key) || null;
const selectedGroup = () => groupOf(ANON.selected);

/* Where each word is: its turn and its place in the turn. */
function wordPlaces(){
  const places = new Map();
  PROOF.turns.forEach((turn, turnIndex) => {
    turn.words.forEach((word, wordIndex) => places.set(word.id, [turnIndex, wordIndex]));
  });
  return places;
}

/* The words of a span, in order; none if it is not a run inside one turn. */
function wordsOf(places, span){
  const first = places.get(span[0]);
  const last = places.get(span[1]);
  if (!first || !last || first[0] !== last[0]) return [];
  return PROOF.turns[first[0]].words.slice(first[1], last[1] + 1);
}

/* Whether every word of one span is a word of the other. */
function wordsInside(span, other){
  const places = wordPlaces();
  const inner = wordsOf(places, span);
  const outer = new Set(wordsOf(places, other).map(word => word.id));
  return inner.length > 0 && inner.every(word => outer.has(word.id));
}

/* A run of words, with the five words on either side of it. */
function inContext(places, span){
  const first = places.get(span[0]);
  const last = places.get(span[1]);
  if (!first || !last || first[0] !== last[0]) return {before:"", after:""};
  const words = PROOF.turns[first[0]].words.map(word => word.text);
  return {
    before:words.slice(Math.max(0, first[1] - 5), first[1]).join(" "),
    after:words.slice(last[1] + 1, last[1] + 6).join(" ")
  };
}

/* ---------- the transcript ---------- */

/* One place as a chip. Dashed: free. Filled: fixed and masked, and it
   shows the pseudonym, unless its group is selected: then it shows the
   words with the pseudonym as a small label above them. A solid outline:
   fixed and left visible. While a group is selected, every other chip is
   gray. */
function chipHtml(group, place, inner, more = ""){
  const look = lookOf(group, place);
  const chosen = ANON.selected === group.key;
  const classes = ["chip", look];
  if (chosen) classes.push("sel");
  else if (ANON.selected) classes.push("dim");
  if (look === "masked"){
    if (chosen){
      classes.push("reveal");
      inner = `<span class="ps">${esc(group.pseudonym)}</span>${inner}`;
    } else {
      inner = esc(place.shown || group.pseudonym);
    }
  }
  return `<span class="${classes.join(" ")}" data-cat="${baseCategory(group.category)}"` +
    ` data-g="${escAttr(group.key)}" data-p="${escAttr(place.key)}"${more}>${inner}</span>`;
}

function anonTurnHtml(turn, marks){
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
    html += mark
      ? chipHtml(mark.group, mark.place, plain,
          ` data-first="${words[0].id}" data-last="${words[words.length - 1].id}"`)
      : plain;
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
  const groups = ANON.view ? ANON.view.groups : [];
  const places = wordPlaces();
  const marks = placesByWord(groups, span => wordsOf(places, span).map(word => word.id));
  /* A speaker's name is a place too: it stands before their turns. */
  const names = new Map();
  for (const group of groups){
    for (const place of group.places) if (place.speaker != null) names.set(place.speaker, {group, place});
  }
  const top = $("sheet").scrollTop;
  box.innerHTML = PROOF.turns.map((turn, index) => {
    const name = names.get(turn.speaker);
    return turnArticle(turn, index, {
      label:PROOF.labels.get(turn.speaker) || tr("speaker.n", {n: turn.speaker}),
      labelHtml:name ? chipHtml(name.group, name.place, esc(name.place.text)) : "",
      html:anonTurnHtml(turn, marks)
    });
  }).join("");
  $("sheet").scrollTop = top;
  watchTurns();
}

/* A match in the anonymized text; a closed masked chip is marked whole.
   Null if the turn has changed since the search. */
export function anonRange(text, turn, from, to){
  const spans = wordSpans(turn.text);
  const words = wordsBetween(spans, from, to);
  if (!words || from < spans[words[0]][0] || to > spans[words[1]][1]) return null;
  const [first, last] = words;
  const range = document.createRange();
  const start = wordElement(text, turn, first);
  if (start.dataset.first) range.setStartBefore(start);
  else range.setStart(start.firstChild, from - spans[first][0]);
  const end = wordElement(text, turn, last);
  if (end.dataset.first) range.setEndAfter(end);
  else range.setEnd(end.firstChild, to - spans[last][0]);
  return range;
}

/* The element of word `index` of a turn: its own, or the closed masked
   chip that stands for it. */
function wordElement(text, turn, index){
  const at = id => turn.words.findIndex(word => String(word.id) === id);
  return text.querySelector(`[data-w="${turn.words[index].id}"]`)
    || [...text.querySelectorAll("[data-first]")]
      .find(chip => at(chip.dataset.first) <= index && index <= at(chip.dataset.last));
}

/* ---------- the key ---------- */

function rowHtml(group, places, inKind){
  const chosen = ANON.selected === group.key;
  const look = lookOfGroup(group);
  const fresh = group.decision ? group.places.filter(place => !place.fixed) : [];
  const key = escAttr(group.key);
  let html = `<div class="key-row ${look}${chosen ? " sel" : ""}${inKind ? " in-kind" : ""}"
        data-cat="${baseCategory(group.category)}" data-g="${key}" data-drop="group:${key}">
      <span class="key-grip" title="${escAttr(tr("key.drag_group"))}">⠿</span>
      <span class="key-mark ${look}"></span>
      ${chosen
        ? `<input class="key-rename" data-g="${key}" spellcheck="false" autocomplete="off"
                  value="${escAttr(group.name)}" title="${escAttr(tr("key.rename"))}">`
        : `<span class="key-name" title="${escAttr(group.wordings.join(" · "))}">${esc(group.name)}</span>`}
      ${hasSpeaker(group) ? `<span class="key-badge">${tr("key.speaker")}</span>` : ""}
      ${fresh.length ? `<span class="key-new">${tr("key.new_n", {n: fresh.length})}</span>` : ""}
      <span class="key-count">${group.wordings.length > 1 ? "+" + (group.wordings.length - 1) + " · " : ""}×${group.places.length}</span>
      <span class="key-arrow">→</span>
      <input class="key-pseudonym" data-g="${key}" spellcheck="false" autocomplete="off"
             value="${escAttr(look === "masked" ? group.pseudonym : "")}"
             placeholder="${escAttr(look === "visible" ? tr("key.visible") : group.pseudonym)}">
    </div>`;
  if (!chosen) return html;
  /* The selected group is open: its wordings, its places (a new one first),
     and what can be decided. */
  const listed = [...group.places].sort((a, b) => Number(a.fixed) - Number(b.fixed));
  const several = group.places.length > 1;
  const enter = fresh.length ? tr("key.take_in", {n: fresh.length}) : look === "free" ? tr("key.mask") : "";
  html += `<div class="key-detail" data-cat="${baseCategory(group.category)}">
      ${group.wordings.length > 1 ? `<div class="key-wordings">${group.wordings.map(esc).join(" · ")}</div>` : ""}
      <div class="key-places">${listed.map(place => {
        const around = place.span ? inContext(places, place.span) : null;
        return `<div class="key-place${place.fixed ? "" : " free"}" data-goto="${escAttr(place.key)}">
          ${several ? `<span class="key-grip" title="${escAttr(tr("key.drag_place"))}">⠿</span>` : ""}
          <span>${around
            ? `…${esc(around.before)} <b>${esc(place.text)}</b> ${esc(around.after)}…`
            : `<b>${esc(place.text)}</b>, ${tr("key.speaker_name", {n: place.speaker})}`}</span>
          ${place.fixed || !group.decision ? "" : `<span class="key-new">${tr("key.new")}</span>`}
          ${several ? `<button class="key-out" data-out="${escAttr(place.key)}"
                               title="${escAttr(tr("key.move_out"))}">⤵</button>` : ""}
        </div>`;
      }).join("")}</div>
      ${several ? `<div class="key-hint">⤵ ${tr("key.move_out")}</div>` : ""}
      <div class="key-actions">
        ${enter ? `<button class="primary" data-act="enter">${esc(enter)} <small>⏎</small></button>` : ""}
        ${look === "visible" && !fresh.length
          ? `<button data-act="mask">${esc(tr("key.mask_as", {pseudonym: group.pseudonym}))}</button>` : ""}
        ${look !== "visible" || fresh.length
          ? `<button data-act="visible">${tr("key.leave_visible")} <small>␣</small></button>` : ""}
        ${hasSpeaker(group) ? "" : `<button data-act="dismiss" title="${escAttr(tr("key.not_pd"))}">${tr("key.not_pd_short")} <small>Del</small></button>`}
      </div>
    </div>`;
  return html;
}

function renderKey(){
  const box = $("key");
  const view = ANON.view;
  if (!view){ box.innerHTML = ""; return; }
  const groups = view.groups;
  const places = wordPlaces();
  const undecided = groups.filter(hasFree).length;
  let html = `<div class="key-head"><h3>${tr("key.title")}</h3>
      <span class="key-progress">${tr("key.progress", {n: groups.length - undecided, total: groups.length})}</span>
      <button data-act="next" ${undecided ? "" : "disabled"}>${tr("key.next")}</button></div>`;
  for (const category of ALL_CATEGORIES){
    const base = baseCategory(category.key);
    if (category.kind && ANON.folded.has(base)) continue;
    const mine = groups.filter(group => filedUnder(group.category) === category.key);
    const within = category.kind ? mine.length
      : groups.filter(group => baseCategory(group.category) === category.key).length;
    html += `<div class="key-category${category.kind ? " kind" : ""}" data-cat="${base}" data-fold="${category.key}"
                  data-drop="category:${category.key}">
        <span class="swatch"></span>${tr(category.name)} <span class="n">${within || ""}</span></div>`;
    if (!ANON.folded.has(category.key)) html += mine.map(group => rowHtml(group, places, category.kind)).join("");
  }
  const shut = ANON.folded.has("dismissed");
  html += `<div class="key-dismissed" data-cat="other">
      <div class="key-category" data-fold="dismissed" data-drop="dismissed"><span class="swatch"></span>${tr("key.not_pd")}
        <span class="n">${view.dismissed.length || ""}</span><span class="n">${shut ? "▸" : "▾"}</span></div>
      ${shut ? "" : view.dismissed.length
        ? view.dismissed.map((entry, index) => `<div class="key-row"><span class="key-name">${esc(entry.text)}</span>
            <span class="key-count">×${entry.spans.length}</span>
            <button data-restore="${index}">${tr("key.put_back")}</button></div>`).join("")
        : `<div class="key-dismissed-empty">${tr("key.dismissed_empty")}</div>`}</div>`;
  /* Drawing again replaces every field: the caret goes back where it was. */
  const held = fieldOf(document.activeElement);
  const top = box.scrollTop;
  box.innerHTML = html;
  box.scrollTop = top;
  const again = held && box.querySelector(`.${held.classList[0]}[data-g="${held.dataset.g}"]`);
  if (again) again.focus();
}

/* The field of the key an element is, if it is one: a group's pseudonym or
   its name. */
const fieldOf = element =>
  element && element.matches && element.matches(".key-pseudonym, .key-rename") ? element : null;

/* While the search is running, this must be visible: otherwise a person
   will think everything was found. */
function renderScan(){
  const bar = $("scan");
  if (!PROOF.turns.length){ bar.className = "scan"; bar.innerHTML = ""; return; }
  if (ANON.error){
    bar.className = "scan busy";
    bar.innerHTML = `<b>${esc(ANON.error)}</b>`;
  } else if (!["done", "failed"].includes(PROGRESS.detectors.stage)){
    bar.className = "scan busy";
    bar.innerHTML = `<span class="spin"></span><b>${tr("scan.preparing")}</b>
      <span class="scan-note">${tr("scan.preparing_note")}</span>`;
  } else if (ANON.scanning || !ANON.view){
    bar.className = "scan busy";
    bar.innerHTML = `<span class="spin"></span><b>${tr("scan.running")}</b>
      <span class="scan-note">${tr("scan.running_note")}</span>`;
  } else {
    bar.className = "scan";
    bar.innerHTML = "";
  }
}

export function renderAnon(){
  if (ANON.selected && !selectedGroup()) ANON.selected = null;
  renderAnonText();
  renderKey();
  renderScan();
  drawHints();
  // The export tab says whether everything found was decided.
  if (!$("exportView").hidden) renderExport();
}

/* ---------- selecting ---------- */

/* Shows a group where the person is not looking: its first chip in the
   text ("text"), its row in the key ("key"), or both. */
function reveal(key, where){
  const group = groupOf(key);
  if (!group) return;
  if (where !== "key") showPlace((group.places.find(place => place.span) || group.places[0]).key);
  if (where !== "text"){
    const row = $("key").querySelector(`.key-row[data-g="${key}"]`);
    if (row) row.scrollIntoView({block:"nearest", behavior:"smooth"});
  }
}

function showPlace(key){
  const chip = $("anonTurns").querySelector(`.chip[data-p="${key}"]`);
  if (!chip) return;
  chip.scrollIntoView({block:"center", behavior:"smooth"});
  chip.classList.remove("flash");
  void chip.offsetWidth;
  chip.classList.add("flash");
}

/* Selects a group, or none. Nothing is saved by it. */
export function selectInAnon(key, where){
  ANON.selected = key;
  renderAnon();
  if (key && where) reveal(key, where);
}

/* On to the next group, in the order of the text, that has a place nobody
   decided on. */
function selectNext(at){
  const next = nextUndecided(ANON.view ? ANON.view.groups : [], at);
  if (next) selectInAnon(next.key, "both");
}

/* ---------- what the person does ---------- */

/* One thing the person did in this tab: the application stores it and
   replies with what the tab shows now, and with the group it was about,
   which stays selected. */
export async function anonAct(call){
  const was = ANON.selected;
  const reply = await sendEdit(call, {check:false});
  if (!reply.ok && reply.kind !== "stale" && reply.error) alert(reply.error);
  /* Unless the person selected something else while it was on its way. */
  reply.stayed = ANON.selected === was;
  if (reply.ok && reply.about && reply.stayed) ANON.selected = reply.about;
  if (!ANON.view) void searchPersonalData();
  else renderAnon();
  return reply;
}

/* Enter, Space and Delete: if the group had a place nobody decided on, the
   selection moves on to the next such group. */
async function decide(group, call){
  const had = hasFree(group);
  const reply = await anonAct(call);
  if (reply.ok && had && reply.stayed) selectNext(group.at);
  return reply;
}

/* Masks a group. A typed pseudonym that another masked group has may mean
   that the two are one: the toast offers to merge them. */
async function mask(group, pseudonym = null){
  const reply = await decide(group, revision => app.interview_mask(revision, group.key, pseudonym));
  const masked = reply.ok && pseudonym && groupOf(reply.about);
  const same = masked && samePseudonym(ANON.view.groups, masked);
  if (same){
    toast(tr("toast.same_pseudonym", {pseudonym: masked.pseudonym, name: same.name}),
          tr("toast.merge"), () => merge(groupOf(masked.key), groupOf(same.key)));
  }
  return reply;
}
const leaveVisible = group =>
  decide(group, revision => app.interview_leave_visible(revision, group.key));

/* "This is right, go on": never changes a decision that was made, and
   always moves to the next group with something to decide. */
function enter(group){
  const command = enterCommand(group);
  if (command === "mask") return mask(group);
  if (command === "take_in") return decide(group, revision => app.interview_take_in(revision, group.key));
  selectNext(group.at);
}

async function dismissGroup(group){
  if (hasSpeaker(group)) return;
  const spans = group.places.map(place => place.span);
  const reply = await decide(group, revision => app.interview_dismiss(revision, spans, "personal_data"));
  if (reply.ok) done(tr("toast.not_pd", {name: group.name}));
}

async function dismissPlace(place){
  if (!place.span) return;
  const reply = await anonAct(revision => app.interview_dismiss(revision, [place.span], "personal_data"));
  if (reply.ok) done(tr("toast.not_pd", {name: place.text}));
}

async function setCategory(group, category){
  const reply = await anonAct(revision => app.interview_set_category(revision, group.key, category));
  if (reply.ok) done(tr("toast.category", {name: group.name, category: categoryName(category)}));
}

/* Two groups are one: the one joined into keeps its category, pseudonym
   and decision, and stays selected and open. */
async function merge(group, into){
  const reply = await anonAct(revision => app.interview_join_entities(revision, group.key, into.key));
  if (reply.ok) done(tr("toast.merged", {name: group.name, into: into.name}));
}

const placeOf = key => {
  for (const group of ANON.view ? ANON.view.groups : []){
    const place = group.places.find(item => item.key === key);
    if (place) return {group, place};
  }
  return null;
};

/* "Move out of this group": the place is free again, and the application
   says where it shows now. The toast tells the person. */
async function moveOut(place){
  const reply = await anonAct(revision => app.interview_move_out(revision, place.key));
  const now = reply.ok && placeOf(place.key);
  if (!now) return;
  const message = now.group.places.length < 2 ? tr("toast.out_alone", {text: place.text})
    : tr(now.group.decision ? "toast.out_new" : "toast.out_like", {text: place.text, name: now.group.name});
  done(message);
}

async function movePlace(place, into){
  const reply = await anonAct(revision => app.interview_move_place(revision, place.key, into.key));
  if (reply.ok) done(tr("toast.moved", {text: place.text, name: into.name}));
}

/* The person's own name for a group. Emptied, it is the one taken from the
   text again. */
function rename(group, value){
  const name = value.trim();
  if (name === group.name || (!name && !group.named)) return;
  return anonAct(revision => app.interview_rename(revision, group.key, name));
}

/* Says what a step did, and offers to take it back. */
function done(message){
  toast(message, tr("toast.undo"), undoAnon);
}

async function putBack(entry){
  const reply = await anonAct(revision => app.interview_restore(revision, entry.spans));
  const back = reply.ok && ANON.view
    && ANON.view.groups.find(group => group.places.some(place => place.key === "w" + spanKey(entry.spans[0])));
  if (back) selectInAnon(back.key, "both");
}

/* The pseudonym is edited in place. Typing one masks the group; emptying
   the field of a masked group leaves it visible. `entered`: with Enter,
   which also says "go on". */
function commitPseudonym(group, value, entered){
  const command = typedCommand(group, value);
  if (command === "visible") return leaveVisible(group);
  if (command === "mask") return mask(group, value.trim());
  if (entered) return enter(group);
}

/* ---------- menus ---------- */

function groupItems(group){
  const fresh = group.decision ? group.places.filter(place => !place.fixed).length : 0;
  const others = ANON.view.groups.filter(other => other.key !== group.key);
  return [
    fresh && {label:tr("key.take_in", {n: fresh}), run:() => enter(group)},
    group.decision !== "masked" && {label:tr("key.mask_as", {pseudonym: group.pseudonym}), run:() => mask(group)},
    (group.decision !== "visible" || fresh) && {label:tr("key.leave_visible"), run:() => leaveVisible(group)},
    {label:tr("key.move_to_category"), more:() => ALL_CATEGORIES
      .filter(category => category.key !== filedUnder(group.category))
      .map(category => ({
        label:(category.kind ? "\u2003" : "") + tr(category.name),
        run:() => setCategory(group, category.key)
      }))},
    others.length && {label:tr("key.merge_into"), more:() => others.map(other => ({
      label:other.name,
      note:other.decision === "masked" ? other.pseudonym : "",
      run:() => merge(group, other)
    }))},
    !hasSpeaker(group) && {label:tr("key.group_not_pd"), run:() => dismissGroup(group)}
  ].filter(Boolean);
}

/* The menu of a chip: what can be done to this place, then to its group. */
function placeItems(group, place){
  const others = ANON.view.groups.filter(other => other.key !== group.key);
  return [
    {head:tr("key.this_place", {text: place.text})},
    group.places.length > 1 && {label:tr("key.move_out"), run:() => moveOut(place)},
    others.length && {label:tr("key.move_to_group"), more:() => others.map(other => ({
      label:other.name,
      note:other.decision === "masked" ? other.pseudonym : "",
      run:() => movePlace(place, other)
    }))},
    place.span && {label:tr("key.place_not_pd"), run:() => dismissPlace(place)},
    {head:tr("key.the_group", {name: group.name})},
    ...groupItems(group)
  ].filter(Boolean);
}

function showMenu(items, x, y){
  const menu = $("anonMenu");
  menu.innerHTML = items.map((item, index) => item.head
    ? `<div class="anon-menu-head">${esc(item.head)}</div>`
    : `<button type="button" data-item="${index}"><span>${esc(item.label)}</span>` +
      `<small>${item.more ? "▸" : esc(item.note || "")}</small></button>`).join("");
  menu.hidden = false;
  drawHints();
  menu.style.left = Math.max(0, Math.min(x, window.innerWidth - menu.offsetWidth - 8)) + "px";
  menu.style.top = Math.max(0, Math.min(y, window.innerHeight - menu.offsetHeight - 8)) + "px";
  menu.onclick = event => {
    const picked = event.target.closest("[data-item]");
    if (!picked) return;
    const item = items[Number(picked.dataset.item)];
    if (item.more){
      showMenu([{head:item.label}, ...item.more()], parseInt(menu.style.left), parseInt(menu.style.top));
    } else {
      hideAnonMenu();
      void item.run();
    }
  };
}

export function hideAnonMenu(){
  $("anonMenu").hidden = true;
  drawHints();
}

/* What to mark the selected words as. */
function showHandMenu(x, y){
  hideMarkHint();
  showMenu([{head:tr("hand.head")}, ...HAND_CATEGORIES.map(category => ({
    label:tr(category.name), run:() => markSelection(category.key)
  }))], x, y);
}

/* Words the search missed are marked by selecting them. Nothing in the
   text says so, so a small button appears by the words once they are
   selected; it opens what a right-click on them opens. */
export function placeMarkHint(){
  const hint = $("markHint");
  if (!anonSelection() || !$("anonMenu").hidden){ hint.hidden = true; return; }
  const box = window.getSelection().getRangeAt(0).getBoundingClientRect();
  hint.hidden = false;
  hint.style.left = Math.max(8, Math.min(box.right - hint.offsetWidth, window.innerWidth - hint.offsetWidth - 8)) + "px";
  hint.style.top = Math.min(box.bottom + 6, window.innerHeight - hint.offsetHeight - 8) + "px";
}

export function hideMarkHint(){ $("markHint").hidden = true; }

export function markHintClicked(){
  const box = $("markHint").getBoundingClientRect();
  showHandMenu(box.left, box.top);
}

/* A right-click: on selected words, what to mark them as; on a chip or a
   row of the key, what can be done to its group. Elsewhere the ordinary
   menu. */
export function openAnonMenu(event){
  const on = event.target.closest(".chip, .key-row[data-g]");
  /* A right-click selects the word under it by itself. Words selected
     inside the chip that was clicked are therefore not a selection to
     mark: the click was on the chip. */
  const marked = anonSelection();
  const inChip = marked && on && on.dataset.first
    && wordsInside(marked, [Number(on.dataset.first), Number(on.dataset.last)]);
  if (inChip) window.getSelection().removeAllRanges();
  if (marked && !inChip){
    event.preventDefault();
    showHandMenu(event.clientX, event.clientY);
    return;
  }
  const group = on && groupOf(on.dataset.g);
  if (!group) return;
  event.preventDefault();
  const chip = on.classList.contains("chip");
  if (ANON.selected !== group.key) selectInAnon(group.key, chip ? "key" : null);
  const place = chip && group.places.find(item => item.key === on.dataset.p);
  showMenu(place ? placeItems(group, place) : [{head:group.name}, ...groupItems(group)],
           event.clientX, event.clientY);
}

/* ---------- the events of the tab ---------- */

export function anonTextClicked(event){
  if (anonSelection()) return;   // dragging over a chip selects text, it does not select the group
  const chip = event.target.closest(".chip");
  if (!chip){
    if (ANON.selected) selectInAnon(null);
    return;
  }
  selectInAnon(chip.dataset.g, "key");
  /* The small label above a masked chip leads to the pseudonym's field. */
  if (event.target.classList.contains("ps")){
    const field = $("key").querySelector(`.key-pseudonym[data-g="${chip.dataset.g}"]`);
    if (field){ field.focus(); field.select(); }
  }
}

export function keyClicked(event){
  const target = event.target;
  const button = target.closest("[data-act]");
  if (button){
    const group = selectedGroup();
    const act = button.dataset.act;
    if (act === "next") selectNext(group ? group.at : null);
    else if (!group) return;
    else if (act === "enter") void enter(group);
    else if (act === "mask") void mask(group);
    else if (act === "visible") void leaveVisible(group);
    else if (act === "dismiss") void dismissGroup(group);
    return;
  }
  if (target.dataset.restore){ void putBack(ANON.view.dismissed[Number(target.dataset.restore)]); return; }
  if (target.dataset.out){
    const found = placeOf(target.dataset.out);
    if (found) void moveOut(found.place);
    return;
  }
  const place = target.closest("[data-goto]");
  if (place){ showPlace(place.dataset.goto); return; }
  if (fieldOf(target) || target.closest(".key-detail")) return;
  const row = target.closest(".key-row[data-g]");
  if (row){
    if (ANON.selected !== row.dataset.g) selectInAnon(row.dataset.g, "text");
    return;
  }
  const fold = target.closest("[data-fold]");
  if (fold){
    const key = fold.dataset.fold;
    if (ANON.folded.has(key)) ANON.folded.delete(key); else ANON.folded.add(key);
    renderKey();
  }
}

/* The caret in a pseudonym's field selects its group. */
export function keyFocused(event){
  const field = event.target;
  if (!field.classList.contains("key-pseudonym") || ANON.selected === field.dataset.g) return;
  selectInAnon(field.dataset.g, "text");
  const again = $("key").querySelector(`.key-pseudonym[data-g="${field.dataset.g}"]`);
  if (again){ again.focus(); again.select(); }
}

/* Leaving a field says what was typed in it. */
export function keyLeft(event){
  const field = fieldOf(event.target);
  if (!field || field.dataset.done) return;
  const group = groupOf(field.dataset.g);
  if (!group) return;
  if (field.classList.contains("key-rename")) void rename(group, field.value);
  else void commitPseudonym(group, field.value, false);
}

/* The keys of the tab. In a pseudonym's field Enter says what was typed
   and Esc takes it back. Outside any field: Enter, Space and Delete decide
   on the selected group, Tab goes to the next undecided one, Esc
   deselects. No key is a letter: a letter is another one on another
   layout. */
export function anonKeyPressed(event){
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  const menu = $("anonMenu");
  if (event.key === "Escape" && !menu.hidden){ hideAnonMenu(); return; }
  const field = fieldOf(event.target);
  const group = field ? groupOf(field.dataset.g) : selectedGroup();
  if (event.key === "Tab"){
    event.preventDefault();
    if (field) field.blur();   // which says what was typed in it
    selectNext(group ? group.at : null);
    return;
  }
  if (field){
    if (event.key === "Enter" && group){
      event.preventDefault();
      field.dataset.done = "1";
      field.blur();
      if (field.classList.contains("key-rename")) void rename(group, field.value);
      else void commitPseudonym(group, field.value, true);
    } else if (event.key === "Escape"){
      field.dataset.done = "1";
      field.blur();
      renderKey();
    }
    return;
  }
  if (isTypingTarget(event.target) || event.target.tagName === "BUTTON") return;
  if (event.key === "Escape"){ if (ANON.selected) selectInAnon(null); return; }
  if (!group) return;
  if (event.key === "Enter"){ event.preventDefault(); void enter(group); }
  else if (event.code === "Space"){ event.preventDefault(); void leaveVisible(group); }
  else if (event.key === "Delete" || event.key === "Backspace"){ event.preventDefault(); void dismissGroup(group); }
}

/* Asks for the text to be searched for personal data. The application
   searches only if the text changed since the last time, or if `fresh`:
   something the search depends on has changed. */
export async function searchPersonalData(fresh = false){
  if (!PROOF.turns.length || ANON.scanning) return;
  if (!["done", "failed"].includes(PROGRESS.detectors.stage)) return;   // asked again once the detectors are there
  ANON.scanning = true;
  ANON.error = "";
  renderAnon();
  const reply = await sendEdit(() => app.interview_anonymization(fresh), {check:false});
  // The interview was let go of meanwhile: the tab is another interview's now.
  if (reply.kind === "gone") return;
  ANON.scanning = false;
  if (!reply.ok && reply.kind !== "stale") ANON.error = reply.error || tr("error.empty_reply");
  renderAnon();
}

/* Undo and redo are the one history the tabs share. Here they also select
   the group the step was about: after Enter has moved on, that is the way
   back to the group one has just left. */
async function stepIn(redo){
  hideToast();
  const reply = await undoIn("anonymization", redo);
  if (reply.ok && reply.about && groupOf(reply.about)) selectInAnon(reply.about, "both");
  return reply;
}
export function undoAnon(){ return stepIn(false); }
export function redoAnon(){ return stepIn(true); }

/* ---------- dragging ----------
   A group is dragged by its handle onto a category, onto another group or
   onto "not personal data"; one place by its own handle onto a group or
   onto "not personal data". Built on pointer events, not on the browser's
   drag and drop, which the window's two engines treat differently. */
const DRAG = {held:null};
/* What a drop target says while something is held over it. */
const DROP_SAYS = {category:"drop.category", merge:"drop.merge", move:"drop.move", dismiss:"drop.dismiss"};

export function keyGripPressed(event){
  const grip = event.target.closest(".key-grip");
  if (!grip || event.button !== 0) return;
  event.preventDefault();
  const line = grip.closest(".key-place");
  const found = line ? placeOf(line.dataset.goto) : null;
  const group = found ? found.group : groupOf(grip.closest(".key-row").dataset.g);
  if (!group) return;
  const ghost = document.createElement("div");
  ghost.className = "key-ghost";
  ghost.dataset.cat = baseCategory(group.category);
  ghost.textContent = found ? found.place.text : group.name;
  document.body.append(ghost);
  DRAG.held = {
    dragged:{
      group:group.key, category:group.category, place:found ? found.place.key : null,
      speaker:found ? found.place.speaker != null : hasSpeaker(group)
    },
    ghost, drop:null
  };
  dragMoved(event);
}

export function dragMoved(event){
  const held = DRAG.held;
  if (!held) return;
  held.ghost.style.left = event.clientX + 12 + "px";
  held.ghost.style.top = event.clientY + 8 + "px";
  document.querySelectorAll(".key .drop").forEach(node => node.classList.remove("drop"));
  const under = document.elementFromPoint(event.clientX, event.clientY);
  const target = under && under.closest("[data-drop]");
  held.drop = target ? dropCommand(held.dragged, target.dataset.drop) : null;
  if (held.drop){
    target.classList.add("drop");
    target.dataset.says = tr(DROP_SAYS[held.drop.command]);
  }
  /* Near its edge the key scrolls under what is held. */
  const key = $("key");
  const box = key.getBoundingClientRect();
  if (event.clientY < box.top + 50) key.scrollTop -= 14;
  if (event.clientY > box.bottom - 50) key.scrollTop += 14;
}

export function dragEnded(){
  const held = DRAG.held;
  if (!held) return;
  DRAG.held = null;
  held.ghost.remove();
  document.querySelectorAll(".key .drop").forEach(node => node.classList.remove("drop"));
  const drop = held.drop;
  const group = groupOf(held.dragged.group);
  const found = held.dragged.place ? placeOf(held.dragged.place) : null;
  if (!drop || !group || (held.dragged.place && !found)) return;
  const into = drop.into ? groupOf(drop.into) : null;
  if (drop.command === "category") void setCategory(group, drop.category);
  else if (drop.command === "merge" && into) void merge(group, into);
  else if (drop.command === "move" && into) void movePlace(found.place, into);
  else if (drop.command === "dismiss") void (found ? dismissPlace(found.place) : dismissGroup(group));
}

/* The detectors of the study's language load in the background once
   proofreading begins; until they have, the tab says so and does not search. */
export function renderSetup(){
  const {stage, error} = PROGRESS.detectors;
  const box = $("deep");
  if (stage === "done"){ box.innerHTML = ""; box.style.display = "none"; return; }
  box.style.display = "";
  const text = {
    idle:     [tr("setup.preparing"), tr("setup.idle")],
    models:   [tr("setup.loading"), tr("setup.models")],
    failed:   [tr("setup.failed"), tr("setup.failed_note")]
  }[stage] || [tr("setup.preparing"), ""];
  box.innerHTML = `<div class="setup-row"><span class="spin${stage==="failed"?" bad":""}"></span>
      <b>${text[0]}</b></div><p>${text[1]}</p>
      ${error ? `<p class="err">${esc(error)}</p>` : ""}`;
}

/* Asks for the detectors, unless they were asked for. They are those of a
   study's language: another study starts from "idle" again by itself. */
export async function ensureAnonymizerReady(){
  if (PROGRESS.detectors.stage !== "idle") return;
  try {
    PROGRESS.detectors = (await app.load_detectors()).detectors;
  } catch (error){
    return;
  }
  renderSetup();
  watch();
}

export async function openAnonymizer(){
  await saveTyping();   // what was being typed is saved first
  if (!switchMode("anonymizer")) return;
  renderAnon();
  if (!ANON.view) await searchPersonalData();
}

/* Marking by hand what the program missed.
   Select with the mouse, right-click, choose what it is: the words are
   masked, here and wherever else the same words stand, in a group that
   reads like them or in a new one. From then on it is like any other
   group, and it is selected, so that the pseudonym can be changed. */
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
  const reply = await anonAct(revision => app.interview_mark(revision, span, category));
  if (reply.ok && reply.about) reveal(reply.about, "key");
}
