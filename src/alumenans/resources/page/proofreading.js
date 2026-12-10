/* The proofreading tab: flags, topics, the check. */

import {$, esc, escAttr, formatClock} from "./dom.js";
import {appCall} from "./client.js";
import {switchMode} from "./tabs.js";
import {PROJECT, STUDY_WORDS, renderStudyWords, renderTranscriber, saveContext} from "./session.js";
import {EDITS, PROOF, flagText, placeFlags, sendEdit, takeTranscript} from "./transcript.js";
import {editorOfTurn, renderProofTurns} from "./turn.js";
import {PLAYER, centerInProof, keepingScroll, playFrom, playRange} from "./player.js";
import {renderProofBatch} from "./replace_everywhere.js";
import {ANON} from "./anonymization.js";

/* A flag comes with its reasons: the sources of evidence it rests on. What
   the person reads about a flag is worded from them. */
const PROOF_REASONS = {
  speech_model:{
    get name(){ return tr("reason.speech_model"); },
    get message(){ return tr("reason.speech_model.message"); }
  },
  lexicon:{
    get name(){ return tr("reason.lexicon"); },
    get message(){ return tr("reason.lexicon.message"); }
  }
};

export function resetProofreading(){
  PROOF.sourceName = "";
  PROOF.duration = 0;
  PROOF.notes = "";
  PROOF.guide = "";
  PROOF.turns = [];
  PROOF.labels = new Map();
  ANON.view = null;
  ANON.selected = null;
  ANON.error = "";
  PROOF.issues = [];
  PROOF.stats = {issues:0};
  clearTimeout(PROOF.checkTimer);
  PROOF.replacementDrafts.clear();
  PROOF.revision = 0;
  PROOF.canUndo = false;
  PROOF.canRedo = false;
  PROOF.batch = null;
  PROOF.activeIssueId = "";
  PROOF.reviewTotal = 0;
  PROOF.reviewedCount = 0;
  PROOF.loading = false;
  PROOF.dirty = false;
  PROOF.error = "";
  $("proofTurns").innerHTML = "";
  $("proofIssues").innerHTML = "";
  $("proofTopics").innerHTML = "";
}

export function activeFlagIn(turnIndex){
  if (PROOF.dirty) return null;
  return PROOF.issues.find(
    issue => issue.id === PROOF.activeIssueId && issue.turn_index === turnIndex
  ) || null;
}

export function syncProofNotes(){
  // The guide and notes are set on the transcription tab: they don't belong on proofreading,
  // but they still have to be fetched — the check relies on the names from them.
  const notes = $("interviewNotes").value.trim();
  if (notes === PROOF.notes) return false;
  PROOF.notes = notes;
  PROOF.dirty = true;
  saveContext();
  return true;
}

export function syncProofGuide(){
  const guide = $("interviewGuide").value.trim();
  if (guide === PROOF.guide) return false;
  PROOF.guide = guide;
  saveContext();
  return true;
}

export function renderProofStatus(){
  const status = $("proofStatus");
  status.classList.toggle("busy", PROOF.loading);
  if (PROOF.loading){
    status.textContent = tr("proof.checking_transcript");
  } else if (PROOF.error){
    status.textContent = PROOF.error;
  } else if (PROOF.dirty){
    status.textContent = tr("proof.notes_changed");
  } else {
    status.textContent = "";
  }
}

/* Which turn a control or a piece of text inside it belongs to. */
export function turnIndexOf(node){
  const article = node.closest(".proof-turn");
  return article
    ? PROOF.turns.findIndex(turn => String(turn.id) === article.dataset.proofTurn) : -1;
}

function visibleProofIssues(){
  return PROOF.issues;
}

export function activeProofIssue(){
  const issues = visibleProofIssues();
  let issue = issues.find(item => item.id === PROOF.activeIssueId);
  if (!issue){
    issue = issues[0] || null;
    PROOF.activeIssueId = issue ? issue.id : "";
  }
  return issue;
}

export function renderProofIssues(){
  if (PROOF.dirty){
    $("proofIssues").innerHTML = `
      <div class="proof-review-stale">
        ${tr("proof.stale")}
      </div>`;
    return;
  }
  const issue = activeProofIssue();
  if (!issue){
    $("proofIssues").innerHTML =
      `<div class="proof-issues-empty">${tr("proof.all_checked")}</div>`;
    return;
  }
  const draft = PROOF.replacementDrafts.has(issue.id)
    ? PROOF.replacementDrafts.get(issue.id)
    : (issue.suggestion || "");
  // Remembering a word makes it known to the study: of use only where the
  // flag says the word is not known.
  const canRemember = issue.reasons.includes("lexicon")
    && /^[\p{L}'-]+$/u.test(String(issue.text || "").trim());
  const reasons = issue.reasons.map(reason => PROOF_REASONS[reason]);
  $("proofIssues").innerHTML = `
    <article class="proof-issue" data-proof-issue-row="${escAttr(issue.id)}">
      <div class="proof-issue-head">
        <span class="proof-issue-kind">${esc(reasons.map(reason => reason.name).join(" · "))}</span>
        <time class="proof-issue-time">${formatClock(issue.time)}</time>
      </div>
      <p class="proof-issue-text">${esc(issue.text)}</p>
      <p class="proof-issue-message">${esc(reasons.map(reason => reason.message).join(" "))}</p>
      <label class="proof-replacement">
        <span>${tr("proof.replacement")}</span>
        <input id="proofReplacementInput" value="${escAttr(draft)}"
               placeholder="${escAttr(tr("proof.replacement_placeholder"))}">
      </label>
      <div class="proof-issue-actions">
        ${PLAYER.available ? `<button data-proof-action="listen"
                data-proof-id="${escAttr(issue.id)}">${tr("proof.listen")}</button>` : ""}
        <button data-proof-action="ignore"
                data-proof-id="${escAttr(issue.id)}">${tr("anon.keep")}</button>
        ${canRemember ? `<button data-proof-action="remember"
                data-proof-id="${escAttr(issue.id)}">${tr("proof.remember")}</button>` : ""}
        <button data-proof-action="delete"
                data-proof-id="${escAttr(issue.id)}">${tr("common.delete")}</button>
        <button data-proof-action="everywhere"
                data-proof-id="${escAttr(issue.id)}">${tr("proof.replace_everywhere")}</button>
        <button class="primary" data-proof-action="replace"
                data-proof-id="${escAttr(issue.id)}">${tr("proof.replace")}</button>
      </div>
    </article>
    <div id="proofBatch"></div>
  `;
  renderProofBatch();
}

function currentProofTopics(){
  return PROOF.turns
    .map((turn, index) => ({turn, index}))
    .filter(item => item.turn.topic_start);
}

export function renderProofTopics(){
  const topics = currentProofTopics();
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

export function renderProofSummary(){
  const issues = visibleProofIssues();
  const issue = activeProofIssue();
  const activeIndex = issue ? issues.findIndex(item => item.id === issue.id) : -1;
  PROOF.reviewTotal = Math.max(
    PROOF.reviewTotal,
    PROOF.reviewedCount + issues.length
  );
  $("proofResolvedCount").textContent = String(PROOF.reviewedCount);
  $("proofIssueCount").textContent = String(issues.length);
  $("proofTopicCount").textContent = String(currentProofTopics().length);
  $("proofReviewProgress").textContent = PROOF.loading
    ? tr("proof.checking_text")
    : PROOF.dirty
      ? tr("proof.outdated")
      : issue
        ? tr("proof.remark_of", {n: activeIndex + 1, total: issues.length})
        : tr("proof.checked_of", {n: PROOF.reviewedCount, total: PROOF.reviewTotal});
  $("btnPreviousProofIssue").disabled =
    PROOF.loading || PROOF.dirty || activeIndex <= 0;
  $("btnNextProofIssue").disabled =
    PROOF.loading || PROOF.dirty || activeIndex < 0 || activeIndex >= issues.length - 1;
  $("btnRecheckProof").disabled =
    PROOF.loading || !PROOF.turns.length || !PROOF.dirty;
  $("proofMeta").textContent = [
    PROOF.sourceName,
    PROOF.duration ? formatClock(PROOF.duration) : "",
    trn("count.turns", PROOF.turns.length)
  ].filter(Boolean).join(" · ");
}

export function renderProof(){
  $("btnRecheckProof").disabled =
    PROOF.loading || !PROOF.turns.length || !PROOF.dirty;
  /* Nothing to undo until something has been done. A proofreading check in progress
     has nothing to do with it: undo asks the program nothing, and waiting for
     it to finish is exactly the situation in which a person presses again. */
  $("btnUndoProof").disabled = !PROOF.canUndo;
  $("btnProofToAnonymizer").disabled = PROOF.loading || !PROOF.turns.length;
  renderProofStatus();
  renderProofTurns();
  bindTopicTitles();
  renderProofIssues();
  renderProofTopics();
  renderProofSummary();
}

/* Asks the application to check the transcript. `quiet` is the check that
   follows an edit: it does not announce itself, and it leaves the person on
   the flag they were looking at. */
export async function runProofreading(quiet = false){
  if (!PROOF.turns.length) return false;
  clearTimeout(PROOF.checkTimer);
  syncProofNotes();
  syncProofGuide();
  if (!quiet){
    PROOF.loading = true;
    PROOF.error = "";
    renderProof();
  }
  try {
    const found = await appCall("interview_check", PROOF.guide, PROOF.notes);
    if (!found.ok) throw new Error(found.error || tr("error.check_transcript"));
    PROOF.loading = false;
    if (found.revision !== PROOF.revision){
      // The transcript was edited while it was being checked.
      scheduleCheck();
      return false;
    }
    PROOF.issues = found.flags;
    placeFlags();
    PROOF.replacementDrafts.clear();
    PROOF.stats = {issues:PROOF.issues.length};
    PROOF.dirty = false;
    keepingScroll(renderProof);
    return true;
  } catch (error) {
    PROOF.loading = false;
    PROOF.error = error.message || String(error);
    renderProof();
    return false;
  }
}

/* An edit changes what there is to flag. The check runs again shortly
   after the last edit, not after each keystroke's save. */
export function scheduleCheck(){
  clearTimeout(PROOF.checkTimer);
  PROOF.checkTimer = setTimeout(() => void runProofreading(true), 800);
}

export async function prepareProofreading(){
  await PROJECT.creating;
  const state = PROJECT.state;
  if (!state){
    $("transcribeError").textContent = PROJECT.error;
    return;
  }
  resetProofreading();
  PROOF.sourceName = state.recording || tr("result.default_name");
  PROOF.duration = state.duration;
  PROOF.guide = $("interviewGuide").value.trim();
  PROOF.notes = $("interviewNotes").value.trim();
  takeTranscript(state.transcript);
  switchMode("proofreading");
  renderProof();
  await runProofreading();
  renderTranscriber();
}

export function showProofTurn(index, issueId){
  const row = PROOF.turns[index] ? editorOfTurn(PROOF.turns[index].id) : null;
  if (!row) return;
  document.querySelectorAll(".proof-turn.focused").forEach(element => element.classList.remove("focused"));
  row.closest(".proof-turn").classList.add("focused");
  row.scrollIntoView({behavior:"smooth", block:"center"});
  const mark = [...row.querySelectorAll("[data-proof-issue]")]
    .find(element => element.dataset.proofIssue === issueId);
  if (mark) mark.scrollIntoView({behavior:"smooth", block:"nearest"});
}

export function selectProofIssue(issueId, showInText=false){
  if (PROOF.dirty) return;
  const issue = visibleProofIssues().find(item => item.id === issueId);
  if (!issue) return;
  PROOF.activeIssueId = issue.id;
  PROOF.batch = null;
  renderProofTurns();
  bindTopicTitles();
  renderProofIssues();
  renderProofSummary();
  if (showInText) focusProofIssue(issue);
}

/* Jumping to a remark should put it in the middle of the screen: at the bottom it's
   hardly visible, and the context above and below is exactly what the person
   bases the decision on. */
export function focusProofIssue(issue){
  if (!issue) return;
  const mark = document.querySelector(
    `[data-proof-issue="${CSS.escape(issue.id)}"]`
  );
  const row = editorOfTurn(issue.turn_id);
  document.querySelectorAll(".proof-turn.focused")
    .forEach(element => element.classList.remove("focused"));
  if (row) row.closest(".proof-turn").classList.add("focused");
  centerInProof(mark || row);
}

/* What plays is the sentence containing the word under review: a single word
   torn out of the flow is almost unrecognisable by ear. */
export function listenToProofIssue(issue){
  if (!PLAYER.available) return;
  const word = document.querySelector(
    `[data-proof-issue="${CSS.escape(issue.id)}"] .pw`
  );
  if (word){
    playRange(Number(word.dataset.ps), Number(word.dataset.pe));
    return;
  }
  // No word timings: the turn was edited by hand. Then play the whole turn.
  const turn = PROOF.turns[issue.turn_index];
  if (turn) playRange(turn.start, turn.end);
  else playFrom(Math.max(0, (Number(issue.time) || 0) - 1.5));
}

export function moveProofIssue(offset){
  if (PROOF.dirty) return;
  const issues = visibleProofIssues();
  const index = issues.findIndex(issue => issue.id === PROOF.activeIssueId);
  const next = issues[index + offset];
  if (next) selectProofIssue(next.id, true);
}

/* The person has looked at the flag and leaves the text as it is. The
   application remembers that: the flag does not come back while its words
   read the same. */
export async function keepProofIssue(issue){
  const index = PROOF.issues.indexOf(issue);
  const reply = await sendEdit(
    revision => appCall("interview_dismiss", revision, [issue.span], "proofreading"));
  if (reply.ok){
    PROOF.issues = PROOF.issues.filter(item => item !== issue);
    PROOF.reviewedCount += 1;
    const next = PROOF.issues[Math.min(Math.max(0, index), PROOF.issues.length - 1)] || null;
    PROOF.activeIssueId = next ? next.id : "";
  }
  renderProof();
  const active = activeProofIssue();
  if (active) focusProofIssue(active);
}

/* Removing a word is not the same as replacing it with nothing: at the seam
   a double space and a dangling comma remain. The model often hears a word
   where there was none, and this is the most common edit after replacement. */
/* The audio's words and the text's words are matched in order. So when editing
   the text, the word timings can be neither thrown away nor left as they are: they
   must change exactly as the text changes. Then the turn can still be
   listened to, and «Послушать» ("Listen") lands on the right sentence. */
/* Puts `replacement` in place of the flagged text. The other flags of the
   turn stay, moved by as many characters as the text grew or shrank. */
export async function replaceProofIssue(issue, replacement){
  await EDITS;   // what was being typed is saved first
  if (!PROOF.issues.includes(issue)) return;
  // The flag may be on part of its words: a word without its comma, say.
  // What lies around that part stays.
  const whole = flagText(issue);
  const at = whole.indexOf(issue.text);
  const text = whole.slice(0, at) + replacement + whole.slice(at + issue.text.length);
  const index = PROOF.issues.indexOf(issue);
  const reply = await sendEdit(
    revision => appCall("interview_replace", revision, [[issue.span, text]]));
  if (reply.ok){
    PROOF.issues = PROOF.issues.filter(item => item !== issue);
    PROOF.reviewedCount += 1;
    const next = PROOF.issues[Math.min(Math.max(0, index), PROOF.issues.length - 1)] || null;
    PROOF.activeIssueId = next ? next.id : "";
  }
  renderProof();
  const active = activeProofIssue();
  if (active) focusProofIssue(active);
}

export function bindTopicTitles(){
  document.querySelectorAll("[data-topic-title]").forEach(field => {
    field.onchange = () => {
      const turn = PROOF.turns.find(turnItem => String(turnItem.id) === field.dataset.topicTitle);
      if (!turn) return;
      const title = field.value.trim();
      void sendEdit(revision => appCall("interview_set_topic", revision, turn.id, title))
        .then(renderProofTopics);
    };
  });
}

export function rememberProofWord(issue){
  const word = String(issue.text || "").trim();
  if (!word) return;
  /* It goes into the study dictionary right away. */
  void appCall("study_add_word", word)
    .then(reply => { if (reply && reply.ok) STUDY_WORDS.list = reply.words || []; })
    .then(renderStudyWords)
    .catch(() => {});
  keepProofIssue(issue);
}
