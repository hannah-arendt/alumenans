/* Drawing a turn, and editing one. */

import {$, esc, escAttr, formatClock} from "./dom.js";
import {app} from "./client.js";
import {EDITS, PROOF, knownSpeakers, sendEdit, speakerName} from "./transcript.js";
import {followCaret, indexWords, keepingScroll} from "./player.js";
import {drawFlags, pointAt, watchTurns, wordAt, wordSpans, wordsBetween} from "./marks.js";
import {renderProof} from "./proofreading.js";

/* A turn is a text box. The person types in it freely; what they typed is
   sent to the application after a pause and when they leave the turn.
   `unsaved` is the turn that holds typing the application has not got. */
export const TYPING = {timer:null, skip:null, unsaved:null};

function turnOfEditor(editor){
  const id = editor.closest(".proof-turn").dataset.proofTurn;
  return PROOF.turns.find(turn => String(turn.id) === id) || null;
}

export function editorOfTurn(turnId){
  return document.querySelector(
    `.proof-turn[data-proof-turn="${CSS.escape(String(turnId))}"] .proof-turn-text`
  );
}

function editorText(editor){
  return fixQuotes(fixDashes((editor.textContent || "").replace(/\s+/g, " ").trim()));
}

function offsetIn(editor, node, at){
  const before = document.createRange();
  before.selectNodeContents(editor);
  before.setEnd(node, at);
  return before.toString().length;
}

/* How many characters of the turn lie before the caret; null while
   something is selected. */
export function caretOffset(editor){
  const selection = window.getSelection();
  if (!selection || !selection.rangeCount || !selection.isCollapsed) return null;
  const range = selection.getRangeAt(0);
  if (!editor.contains(range.startContainer)) return null;
  return offsetIn(editor, range.startContainer, range.startOffset);
}

/* The words of a turn the caret is at or the selection covers: the turn's
   index, the first word and the last. Null when the caret is not in a
   turn, or the turn has no words. */
export function selectedWords(){
  const selection = window.getSelection();
  if (!selection || !selection.rangeCount) return null;
  const range = selection.getRangeAt(0);
  const inside = range.startContainer.nodeType === 1
    ? range.startContainer : range.startContainer.parentElement;
  const editor = inside ? inside.closest("#proofTurns .proof-turn-text") : null;
  if (!editor || !editor.contains(range.endContainer)) return null;
  const turn = PROOF.turns.indexOf(turnOfEditor(editor));
  const spans = wordSpans(editor.textContent);
  const count = turn < 0 ? 0 : Math.min(spans.length, PROOF.turns[turn].words.length);
  if (!count) return null;
  const from = offsetIn(editor, range.startContainer, range.startOffset);
  const to = offsetIn(editor, range.endContainer, range.endOffset);
  const [first, last] = wordsBetween(spans, from, to) || Array(2).fill(wordAt(spans, from));
  return {turn, first:Math.min(first, count - 1), last:Math.min(last, count - 1)};
}

/* Puts the caret into a turn, `offset` characters in; the page scrolls to
   it unless `scroll` says not to. */
export function focusTurn(turnId, offset, scroll = true){
  const editor = editorOfTurn(turnId);
  if (!editor) return;
  editor.focus({preventScroll:!scroll});
  const caret = document.createRange();
  caret.setStart(...pointAt(editor, offset));
  caret.collapse(true);
  const selection = window.getSelection();
  selection.removeAllRanges();
  selection.addRange(caret);
}

/* Where a change ends in the text it made: the caret belongs there after
   the application has rewritten a turn. */
export function changeEnd(before, after){
  const shorter = Math.min(before.length, after.length);
  let same = 0;
  while (same < shorter && before[same] === after[same]) same++;
  let tail = 0;
  while (tail < shorter - same
         && before[before.length - 1 - tail] === after[after.length - 1 - tail]) tail++;
  return after.length - tail;
}

/* Sends the turn's text if it differs from what the application holds. An
   emptied turn is sent only on leaving: sending it removes the turn. */
export function saveTurn(editor, leaving){
  const turn = turnOfEditor(editor);
  const text = editorText(editor);
  clearTimeout(TYPING.timer);
  if (TYPING.unsaved === editor) TYPING.unsaved = null;
  if (!turn || text === turn.text || (!text && !leaving)) return EDITS;
  return sendEdit(revision => app.interview_retext(revision, turn.id, text)).then(reply => {
    // More may have been typed meanwhile: then the words on the screen are
    // not those the flags are counted by, and the marks stay as they are.
    if (!TYPING.unsaved) drawFlags();
    // The turn's words are other words now, and so is the one the caret is at.
    indexWords();
    followCaret();
    return reply;
  });
}

/* What was typed and not sent yet is sent now: an action that follows
   acts on the text the person sees. */
export function saveTyping(){
  return TYPING.unsaved ? saveTurn(TYPING.unsaved, false) : EDITS;
}

/* Leaves the turn without the usual save: the action that follows carries
   the text itself. */
function leaveUnsaved(editor){
  clearTimeout(TYPING.timer);
  TYPING.unsaved = null;
  TYPING.skip = editor;
  editor.blur();
  TYPING.skip = null;
}

export function splitTurnAtCaret(editor){
  const offset = caretOffset(editor);
  const turn = turnOfEditor(editor);
  if (offset === null || !turn) return;
  const raw = editor.textContent || "";
  const before = fixQuotes(fixDashes(raw.slice(0, offset)));
  const after = fixQuotes(fixDashes(raw.slice(offset)));
  if (!before.trim() || !after.trim()) return;
  leaveUnsaved(editor);
  void sendEdit(revision => app.interview_split(revision, turn.id, before, after))
    .then(reply => {
      keepingScroll(renderProof);
      if (reply.ok) focusTurn(reply.order[reply.order.indexOf(turn.id) + 1], 0);
    });
}

/* Joins the turn at `index` to the one before it and puts the caret where
   they met. */
export function joinTurns(index){
  const first = PROOF.turns[index - 1];
  const second = PROOF.turns[index];
  if (!first || !second) return;
  if (first.speaker !== second.speaker){
    $("proofStatus").textContent = tr("proof.join_other_speaker");
    return;
  }
  // Leaving the turn saves what was typed in it; the join comes after.
  if (document.activeElement) document.activeElement.blur();
  void EDITS.then(() => {
    const saved = PROOF.turns.find(turn => turn.id === first.id);
    const meeting = saved ? saved.text.length + 1 : 0;
    return sendEdit(revision => app.interview_merge(revision, second.id))
      .then(() => {
        keepingScroll(renderProof);
        focusTurn(first.id, meeting);
      });
  });
}

/* Two hyphens in a row are a typed dash. */
export function fixDashes(text){
  return String(text).replace(/(^|[^-])--(?!-)/g, "$1—");
}

/* Straight quotes on the keyboard are the same on both sides, but in Russian
   text they differ. The opening one is the one preceded by a space or the start
   of a line; everything else is a closing one. */
export function fixQuotes(text){
  return String(text)
    .replace(/(^|[\s([{«—-])["'](?=\S)/g, "$1«")
    .replace(/(\S)["'](?=$|[\s.,;:!?)\]}»—-])/g, "$1»");
}

/* Each speaker has a colour, so that who speaks is seen without reading. */
export function speakerColour(speaker){
  return `speaker-${(speaker - 1) % 6 + 1}`;
}

/* A turn, as both tabs draw it: who speaks and when to the left, the text
   to the right, and above it the time where a topic begins. In
   proofreading everything can be changed. With `readOnly`, which gives the
   speaker's label and the text's markup, nothing can. */
export function turnArticle(turn, index, readOnly){
  const topic = !!turn.topic_start;
  const meta = readOnly
    ? `<div class="proof-speaker ${speakerColour(turn.speaker)}">${readOnly.labelHtml || esc(readOnly.label)}</div>
          <div class="proof-time">${formatClock(turn.start)}</div>`
    : `<select class="proof-speaker ${speakerColour(turn.speaker)}" data-speaker-turn
                  aria-label="${escAttr(tr("proof.whose_turn"))}">
            ${knownSpeakers().map(number => `<option value="${number}"
              ${number === turn.speaker ? "selected" : ""}
              >${esc(speakerName(number))}</option>`).join("")}
          </select>
          <div class="proof-time">${formatClock(turn.start)}</div>
          <button class="proof-topic-toggle ${topic ? "on" : ""}"
                  data-topic-toggle>${topic ? tr("proof.remove_timecode") : tr("proof.timecode")}</button>`;
  const title = readOnly
    ? `<span>${esc(turn.topic_title || "")}</span>`
    : `<input class="proof-topic-title" data-topic-title="${escAttr(turn.id)}"
                   value="${escAttr(turn.topic_title || "")}"
                   placeholder="${escAttr(tr("proof.topic_placeholder"))}"
                   spellcheck="false" autocomplete="off">`;
  return `
      <article class="proof-turn${readOnly ? " read-only" : ""}"
               ${readOnly ? "" : `data-proof-turn="${escAttr(turn.id)}"`}>
        <div class="proof-turn-meta">
          ${meta}
        </div>
        <div>
          ${topic ? `<div class="proof-topic-marker">
            <span>[${formatClock(turn.start)}]</span>
            ${title}
          </div>` : ""}
          ${readOnly
            ? `<div class="proof-turn-text">${readOnly.html}</div>`
            : `<div class="proof-turn-text" contenteditable="true" role="textbox"
               spellcheck="false">${esc(turn.text)}</div>`}
        </div>
      </article>`;
}

/* Draws the turns. The turn the caret is in keeps its text box, so the
   caret stays; what is around the box is drawn again, and its text is
   replaced only if the application's differs and nothing typed is unsaved:
   then the application has rewritten the turn (a suggestion taken, an
   undo), and the caret goes to where the change ends. */
export function renderProofTurns(){
  const container = $("proofTurns");
  const editor = document.activeElement && document.activeElement.closest
    ? document.activeElement.closest("#proofTurns .proof-turn-text") : null;
  const kept = editor ? editor.closest(".proof-turn") : null;
  const keptAt = kept
    ? PROOF.turns.findIndex(turn => String(turn.id) === kept.dataset.proofTurn) : -1;
  const html = (from, to) =>
    PROOF.turns.slice(from, to).map((turn, index) => turnArticle(turn, from + index)).join("");
  if (keptAt < 0){
    container.innerHTML = html(0);
  } else {
    while (kept.previousSibling) kept.previousSibling.remove();
    while (kept.nextSibling) kept.nextSibling.remove();
    kept.insertAdjacentHTML("beforebegin", html(0, keptAt));
    kept.insertAdjacentHTML("afterend", html(keptAt + 1));
    const turn = PROOF.turns[keptAt];
    const drawn = document.createElement("template");
    drawn.innerHTML = turnArticle(turn, keptAt);
    kept.querySelector(".proof-turn-meta").replaceWith(drawn.content.querySelector(".proof-turn-meta"));
    const marker = kept.querySelector(".proof-topic-marker");
    if (marker) marker.remove();
    const newMarker = drawn.content.querySelector(".proof-topic-marker");
    if (newMarker) editor.before(newMarker);
    if (TYPING.unsaved !== editor && editorText(editor) !== turn.text){
      const caret = changeEnd(editor.textContent, turn.text);
      editor.textContent = turn.text;
      focusTurn(turn.id, caret);
    }
  }
  indexWords();
  drawFlags();
  watchTurns();
  followCaret();
}
