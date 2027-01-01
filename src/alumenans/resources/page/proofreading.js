/* The proofreading tab: flags, topics, the check. */

import {$, esc, formatClock} from "./dom.js";
import {drawHints} from "./tabs.js";
import {app} from "./client.js";
import {STUDY_WORDS, renderStudyWords} from "./session.js";
import {PROOF, placeFlags, sendEdit} from "./transcript.js";
import {
  TYPING,
  editorOfTurn,
  focusTurn,
  renderProofTurns,
  saveTyping,
  speakerColour
} from "./turn.js";
import {centerInProof, keepingScroll} from "./player.js";
import {drawFlags, forgetFlags, wordAt, wordSpans} from "./marks.js";
import {ANON} from "./anonymization.js";
import {EXPORT} from "./export.js";
import {search} from "./search.js";

export function resetProofreading(){
  PROOF.duration = 0;
  PROOF.stage = "";
  PROOF.turns = [];
  PROOF.labels = new Map();
  PROOF.names = new Map();
  ANON.view = null;
  ANON.selected = null;
  ANON.error = "";
  ANON.scanning = false;
  EXPORT.info = null;
  EXPORT.error = "";
  PROOF.issues = [];
  clearTimeout(PROOF.checkTimer);
  PROOF.revision = 0;
  PROOF.undo = "";
  PROOF.redo = "";
  PROOF.loading = false;
  PROOF.error = "";
  $("proofTurns").innerHTML = "";
  $("proofTopics").innerHTML = "";
  hideFlagMenu();
  // A query, perhaps a respondent's name, is not taken to the next interview.
  $("searchField").value = "";
  search();
}

export function renderProofStatus(){
  const status = $("proofStatus");
  status.classList.toggle("busy", PROOF.loading);
  status.textContent = PROOF.loading ? tr("proof.checking_transcript") : PROOF.error;
}

/* Which turn a control or a piece of text inside it belongs to. */
export function turnIndexOf(node){
  const article = node.closest(".proof-turn");
  return article
    ? PROOF.turns.findIndex(turn => String(turn.id) === article.dataset.proofTurn) : -1;
}

function currentProofTopics(){
  return PROOF.turns
    .map((turn, index) => ({turn, index}))
    .filter(item => item.turn.topic_start);
}

export function renderProofTopics(){
  const topics = currentProofTopics();
  $("proofTopicCount").textContent = String(topics.length);
  if (!topics.length){
    $("proofTopics").innerHTML =
      `<div class="proof-issues-empty">${tr("proof.no_topics")}</div>`;
    return;
  }
  $("proofTopics").innerHTML = topics.map(({turn, index}) => `
    <button class="proof-topic-row" data-show-turn="${index}">
      <time>[${formatClock(turn.start)}]</time>
      <span>${esc(turn.topic_title || turn.text)}</span>
    </button>
  `).join("");
}

export function renderProof(){
  renderProofStatus();
  renderProofTurns();
  bindTopicTitles();
  renderProofTopics();
  renderSpeakerNames();
}

/* The names of the speakers, for the person to give. The fields are made
   anew only when the speakers are others: a field someone is typing in is
   not taken from under them. */
export function renderSpeakerNames(){
  const box = $("speakerNames");
  const speakers = [...new Set(PROOF.turns.map(turn => turn.speaker))].sort((a, b) => a - b);
  if (box.dataset.speakers !== speakers.join(" ") || box.dataset.language !== UI_LANG){
    box.dataset.speakers = speakers.join(" ");
    box.dataset.language = UI_LANG;
    box.innerHTML = speakers.map(number => `
      <label class="speaker-row">
        <span class="speaker-label ${speakerColour(number)}">${tr("speaker.n", {n: number})}</span>
        <input type="text" data-speaker="${number}" autocomplete="off" spellcheck="false">
      </label>`).join("");
  }
  box.querySelectorAll("[data-speaker]").forEach(field => {
    if (field !== document.activeElement) field.value = PROOF.names.get(Number(field.dataset.speaker)) || "";
  });
}

/* Asks the application which words to flag. `quiet` is the check that
   follows an edit: it does not announce itself. */
export async function runProofreading(quiet = false){
  if (!PROOF.turns.length) return;
  clearTimeout(PROOF.checkTimer);
  if (!quiet){
    PROOF.loading = true;
    PROOF.error = "";
    renderProof();
  }
  try {
    const found = await app.interview_check();
    if (found.revision !== PROOF.revision || TYPING.unsaved){
      // The transcript was edited while it was being checked, or is being
      // typed in: the flags would be of other words than those on the screen.
      scheduleCheck();
    } else {
      PROOF.issues = found.flags;
      placeFlags();
      drawFlags();
    }
  } catch (error) {
    PROOF.error = error.message || String(error);
  }
  if (!quiet){
    PROOF.loading = false;
    keepingScroll(renderProof);
  }
}

/* An edit changes what there is to flag. The check runs again shortly
   after the last edit, not after each keystroke's save. */
export function scheduleCheck(){
  clearTimeout(PROOF.checkTimer);
  PROOF.checkTimer = setTimeout(() => void runProofreading(true), 800);
}

/* Goes to a turn: the caret, and with it the position, at its start. */
export function showProofTurn(index){
  const turn = PROOF.turns[index];
  if (!turn) return;
  focusTurn(turn.id, 0);
  centerInProof(editorOfTurn(turn.id));
}

/* The person has looked at the flag and leaves the text as it is. The
   application remembers that: the flag does not come back while its words
   read the same. */
export async function keepFlag(flag){
  // The mark goes at once. If the application does not take the decision,
  // the next check brings the flag back.
  forgetFlags([flag]);
  await sendEdit(revision => app.interview_dismiss(revision, [flag.span], "proofreading"));
}

/* Writes one of the flag's suggestions in place of the flagged words: the
   turn is retyped with the suggestion in it. */
export async function takeSuggestion(flag, suggestion){
  await saveTyping();   // what was being typed is saved first
  if (!PROOF.issues.includes(flag)) return;
  // The flag is on the words without the marks around them: a word
  // without its comma, say. What lies around stays.
  const turn = PROOF.turns[flag.turn_index];
  const texts = turn.words.map(word => word.text);
  const whole = texts.slice(flag.first, flag.last + 1).join(" ");
  const at = whole.indexOf(flag.text);
  texts.splice(flag.first, flag.last - flag.first + 1,
    whole.slice(0, at) + suggestion + whole.slice(at + flag.text.length));
  const reply = await sendEdit(
    revision => app.interview_retext(revision, turn.id, texts.join(" ")));
  if (reply.ok) PROOF.issues = PROOF.issues.filter(item => item !== flag);
  keepingScroll(renderProof);
}

/* The word is right wherever it stands: it goes into the study's words,
   and the check runs again, because a word the study knows is flagged
   nowhere. */
export async function rememberFlaggedWord(flag){
  // The mark goes at once. If the application does not take the word, the
  // check brings the flag back.
  forgetFlags([flag]);
  await app.study_add_word(flag.text.trim())
    .then(reply => { STUDY_WORDS.list = reply.words || []; })
    .then(renderStudyWords)
    .catch(() => {});
  await runProofreading(true);
}

/* A flag comes with its reasons: the sources of evidence it rests on. */
const REASONS = {
  speech_model: () => tr("reason.speech_model"),
  lexicon: () => tr("reason.lexicon")
};

/* The menu of a flag: why the words are flagged, and what can be done
   about it. It opens on a right-click on flagged words; anywhere else the
   system's own menu does. */
export function hideFlagMenu(){
  $("proofMenu").hidden = true;
  drawHints();
}

function flagAt(event){
  const point = document.caretRangeFromPoint
    ? document.caretRangeFromPoint(event.clientX, event.clientY) : null;
  const inside = point && (point.startContainer.nodeType === 1
    ? point.startContainer : point.startContainer.parentElement);
  const editor = inside ? inside.closest("#proofTurns .proof-turn-text") : null;
  if (!editor) return null;
  const before = document.createRange();
  before.selectNodeContents(editor);
  before.setEnd(point.startContainer, point.startOffset);
  const turn = turnIndexOf(editor);
  const word = wordAt(wordSpans(editor.textContent), before.toString().length);
  const flag = PROOF.issues.find(
    item => item.turn_index === turn && item.first <= word && word <= item.last);
  return flag ? {flag, point} : null;
}

export function openFlagMenu(event){
  const found = flagAt(event);
  if (!found) return;
  const flag = found.flag;
  event.preventDefault();
  // The caret goes where the click was: a right-click may have selected
  // the word, and a selection is something to play over and over.
  const selection = window.getSelection();
  selection.removeAllRanges();
  selection.addRange(found.point);
  // Remembering a word makes it known to the study: of use only where the
  // flag says the word is not known.
  const canRemember = flag.reasons.includes("lexicon") && /^[\p{L}'-]+$/u.test(flag.text.trim());
  const menu = $("proofMenu");
  menu.innerHTML =
    `<div class="anon-menu-head">${esc(flag.reasons.map(reason => REASONS[reason]()).join(" · "))}</div>` +
    flag.suggestions.map((suggestion, place) =>
      `<button type="button" class="proof-menu-suggestion" data-flag-action="take" data-suggestion="${place}">${esc(suggestion)}</button>`).join("") +
    `<button type="button" data-flag-action="keep">${tr("proof.keep")}</button>` +
    (canRemember ? `<button type="button" data-flag-action="remember">${tr("proof.remember")}</button>` : "");
  menu.hidden = false;
  drawHints();
  menu.style.left = Math.min(event.clientX, window.innerWidth - menu.offsetWidth - 8) + "px";
  menu.style.top = Math.min(event.clientY, window.innerHeight - menu.offsetHeight - 8) + "px";
  const actions = {take:takeSuggestion, keep:keepFlag, remember:rememberFlaggedWord};
  menu.querySelectorAll("[data-flag-action]").forEach(button => {
    button.onclick = () => {
      hideFlagMenu();
      void actions[button.dataset.flagAction](flag, flag.suggestions[button.dataset.suggestion]);
    };
  });
}

export function bindTopicTitles(){
  document.querySelectorAll("[data-topic-title]").forEach(field => {
    field.onchange = () => {
      const turn = PROOF.turns.find(turnItem => String(turnItem.id) === field.dataset.topicTitle);
      if (!turn) return;
      const title = field.value.trim();
      void sendEdit(revision => app.interview_set_topic(revision, turn.id, title))
        .then(renderProofTopics);
    };
  });
}
