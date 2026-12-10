/* Drawing a turn, and editing one. */

import {$, esc, escAttr, formatClock} from "./dom.js";
import {appCall} from "./client.js";
import {EDITS, PROOF, knownSpeakers, sendEdit} from "./transcript.js";
import {
  PHRASE_GAP,
  PHRASE_LIMIT,
  PLAYER,
  highlightCurrentWord,
  indexPlayableWords,
  keepingScroll
} from "./player.js";
import {activeFlagIn, renderProof} from "./proofreading.js";

/* A turn as its words, each in an element that knows when it is heard and
   which phrase it belongs to: playback highlights the word and plays the
   phrase. A phrase ends at a full stop, exclamation or question mark, at a
   noticeable pause, or when it has become too long. The flag being looked
   at is marked on its words. */
function proofTurnHtml(turn, turnIndex){
  const words = turn.words;
  const flag = activeFlagIn(turnIndex);
  const phraseOf = [];
  let first = 0;
  words.forEach((word, index) => {
    const next = words[index + 1];
    const sentenceEnd = /[.!?…][^\p{L}\p{N}]*$/u.test(word.text);
    const longPause = next && next.start - word.end > PHRASE_GAP;
    const tooLong = word.end - words[first].start > PHRASE_LIMIT;
    if (!next || sentenceEnd || longPause || tooLong){
      const phrase = {start:words[first].start, end:word.end};
      for (let inside = first; inside <= index; inside++) phraseOf[inside] = phrase;
      first = index + 1;
    }
  });
  let html = "";
  words.forEach((word, index) => {
    if (index) html += " ";
    if (flag && index === flag.first){
      html += `<mark class="proof-flag" data-reason="${escAttr(flag.reasons[0])}" ` +
        `data-proof-issue="${escAttr(flag.id)}">`;
    }
    html += `<span class="pw" data-t="${word.start.toFixed(2)}"` +
      ` data-ps="${phraseOf[index].start.toFixed(2)}" data-pe="${phraseOf[index].end.toFixed(2)}">` +
      `${esc(word.text)}</span>`;
    if (flag && index === flag.last) html += "</mark>";
  });
  return html;
}

/* A turn is a text box. The person types in it freely; what they typed is
   sent to the application after a pause and when they leave the turn. */
export const TYPING = {timer:null, skip:null};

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

/* How many characters of the turn lie before the caret; null while
   something is selected. */
export function caretOffset(editor){
  const selection = window.getSelection();
  if (!selection || !selection.rangeCount || !selection.isCollapsed) return null;
  const range = selection.getRangeAt(0);
  if (!editor.contains(range.startContainer)) return null;
  const before = document.createRange();
  before.selectNodeContents(editor);
  before.setEnd(range.startContainer, range.startOffset);
  return before.toString().length;
}

function focusTurn(turnId, offset){
  const editor = editorOfTurn(turnId);
  if (!editor) return;
  editor.focus();
  const walker = document.createTreeWalker(editor, NodeFilter.SHOW_TEXT);
  const caret = document.createRange();
  caret.selectNodeContents(editor);
  caret.collapse(false);
  let left = offset;
  for (let node = walker.nextNode(); node; node = walker.nextNode()){
    if (left <= node.data.length){
      caret.setStart(node, left);
      caret.collapse(true);
      break;
    }
    left -= node.data.length;
  }
  const selection = window.getSelection();
  selection.removeAllRanges();
  selection.addRange(caret);
}

/* Sends the turn's text if it differs from what the application holds. An
   emptied turn is sent only on leaving: sending it removes the turn. */
export function saveTurn(editor, leaving){
  const turn = turnOfEditor(editor);
  const text = editorText(editor);
  if (!turn || text === turn.text || (!text && !leaving)) return EDITS;
  const continues = editor.dataset.saved === "1";
  editor.dataset.saved = "1";
  return sendEdit(revision =>
    appCall("interview_retext", revision, turn.id, text, continues));
}

/* Leaves the turn without the usual save: the action that follows carries
   the text itself. */
function leaveUnsaved(editor){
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
  void sendEdit(revision => appCall("interview_split", revision, turn.id, before, after))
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
    return sendEdit(revision => appCall("interview_merge", revision, second.id))
      .then(() => {
        keepingScroll(renderProof);
        focusTurn(first.id, meeting);
      });
  });
}

/* Two hyphens in a row are a typed dash. */
function fixDashes(text){
  return String(text).replace(/(^|[^-])--(?!-)/g, "$1—");
}

/* Straight quotes on the keyboard are the same on both sides, but in Russian
   text they differ. The opening one is the one preceded by a space or the start
   of a line; everything else is a closing one. */
function fixQuotes(text){
  return String(text)
    .replace(/(^|[\s([{«—-])["'](?=\S)/g, "$1«")
    .replace(/(\S)["'](?=$|[\s.,;:!?)\]}»—-])/g, "$1»");
}

/* A turn, as both tabs draw it: who speaks and when to the left, the text
   to the right, and above it the time where a topic begins. In
   proofreading everything can be changed. With `readOnly`, which gives the
   speaker's label and the text's markup, nothing can. */
export function turnArticle(turn, index, readOnly){
  const topic = !!turn.topic_start;
  const meta = readOnly
    ? `<div class="proof-speaker">${esc(readOnly.label)}</div>
          <div class="proof-time">${formatClock(turn.start)}</div>`
    : `<select class="proof-speaker" data-speaker-turn
                  aria-label="${escAttr(tr("proof.whose_turn"))}">
            ${knownSpeakers().map(number => `<option value="${number}"
              ${number === turn.speaker ? "selected" : ""}
              >${tr("speaker.n", {n: number})}</option>`).join("")}
          </select>
          <div class="proof-time">${formatClock(turn.start)}</div>
          <button class="proof-topic-toggle ${topic ? "on" : ""}"
                  data-topic-toggle>${topic ? tr("proof.remove_timecode") : tr("proof.timecode")}</button>
          ${PLAYER.available ? `<div class="proof-turn-sound">
            <button class="proof-listen-turn" data-listen-turn
                  title="${tr("proof.listen_turn")}" aria-label="${tr("proof.listen_turn")}"
                  ><svg viewBox="0 0 12 12" aria-hidden="true"
                    ><path d="M2.5 1.5L10 6l-7.5 4.5z"/></svg></button>
            <button class="proof-listen-turn" data-pause-turn="1"
                  title="${tr("player.pause")}" aria-label="${tr("player.pause")}"
                  ><svg viewBox="0 0 12 12" aria-hidden="true"
                    ><path d="M3 2h2.2v8H3zM6.8 2H9v8H6.8z"/></svg></button>
          </div>` : ""}`;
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
               spellcheck="true">${proofTurnHtml(turn, index)}</div>`}
        </div>
      </article>`;
}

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
  }
  indexPlayableWords();
  highlightCurrentWord();
}
