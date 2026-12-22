/* Marks on the words of the turns: the flags, the matches of the search and
   the position. The text itself is not touched: the page names ranges of it
   and the engine paints them, so nothing happens to the caret of a person
   who is typing. */

import {$} from "./dom.js";
import {PROOF} from "./transcript.js";
import {editorOfTurn} from "./turn.js";
import {SEARCH} from "./search.js";
import {turnIndexOf} from "./proofreading.js";
import {anonRange} from "./anonymization.js";
import {currentMode} from "./tabs.js";

/* Where the words of a text are: the start and the end of each run between
   spaces. The text of a turn is its words with a space between them, so
   word k of the turn is run k of its text. */
export function wordSpans(text){
  return [...String(text).matchAll(/\S+/g)]
    .map(match => [match.index, match.index + match[0].length]);
}

/* The word a caret is at: the one it is in or touches, else the next one;
   after the last word, the last. -1 where there are no words. */
export function wordAt(spans, offset){
  const index = spans.findIndex(span => offset <= span[1]);
  return index < 0 ? spans.length - 1 : index;
}

/* The words a selection covers, as the first and the last; null if it
   holds no letter of any word. */
export function wordsBetween(spans, from, to){
  const first = spans.findIndex(span => span[1] > from);
  const last = spans.findLastIndex(span => span[0] < to);
  return first < 0 || last < first ? null : [first, last];
}

/* A place in the text of a turn, as the node and the offset inside it:
   typing can leave the text in several pieces. */
export function pointAt(editor, offset){
  const walker = document.createTreeWalker(editor, NodeFilter.SHOW_TEXT);
  let left = offset, last = null;
  for (let node = walker.nextNode(); node; node = walker.nextNode()){
    if (left <= node.data.length) return [node, left];
    left -= node.data.length;
    last = node;
  }
  return last ? [last, last.data.length] : [editor, 0];
}

/* The range of characters `from` to `to` of the text of a turn on screen. */
function textRange(editor, from, to){
  const range = document.createRange();
  range.setStart(...pointAt(editor, from));
  range.setEnd(...pointAt(editor, to));
  return range;
}

/* The range of words `first` to `last` of a turn, as its text stands on
   the screen; null if the turn is not drawn or has no such words. */
function wordRange(turn, first, last){
  const editor = turn ? editorOfTurn(turn.id) : null;
  if (!editor) return null;
  const spans = wordSpans(editor.textContent);
  if (!spans[first]) return null;
  return textRange(editor, spans[first][0], spans[Math.min(last, spans.length - 1)][1]);
}

function paint(name, ranges){
  // An engine without highlights shows the text without the marks.
  if (!globalThis.CSS || !CSS.highlights) return;
  /* WebKit paints a mark from the line above to the line below, but when
     the mark changes it draws again only the words' own boxes, and the rest
     stays on screen. A highlight without a style over the whole of each turn
     on screen makes it draw the turns again. */
  const turns = [...SHOWN].filter(text => text.isConnected).map(text => {
    const range = document.createRange();
    range.selectNode(text);
    return range;
  });
  for (const [each, itsRanges] of [[name, ranges], ["repaint", turns]]){
    // The highlight is changed, never replaced: WebKit draws the words a
    // highlight leaves again only when they are taken out of it.
    if (!CSS.highlights.has(each)) CSS.highlights.set(each, new Highlight());
    const highlight = CSS.highlights.get(each);
    highlight.clear();
    for (const range of itsRanges) highlight.add(range);
  }
}

/* How a flag looks says how sure the program is that the words are wrong:
   a dotted line for an unknown word nobody doubted, a solid one where the
   speech model doubted it too. Why the program thinks so is in the flag's
   menu. */
const FLAG_LOOKS = ["flag-faint", "flag-plain"];

export function flagLook(score){
  return FLAG_LOOKS[score < 0.3 ? 0 : 1];
}

/* The flags that are marked, each with the range of its words. */
const DRAWN = new Map();

function paintFlags(){
  for (const look of FLAG_LOOKS){
    paint(look, [...DRAWN].filter(([flag]) => flagLook(flag.score) === look).map(([, range]) => range));
  }
}

export function drawFlags(){
  DRAWN.clear();
  for (const flag of PROOF.issues){
    const range = wordRange(PROOF.turns[flag.turn_index], flag.first, flag.last);
    if (range) DRAWN.set(flag, range);
  }
  paintFlags();
}

/* A flag goes at once, without waiting for the application. */
export function forgetFlags(gone){
  PROOF.issues = PROOF.issues.filter(flag => !gone.includes(flag));
  for (const flag of gone) DRAWN.delete(flag);
  paintFlags();
}

/* The person has typed in a turn. A flag whose words no longer read what
   it was about goes: the next check says what the new words deserve. */
export function forgetEditedFlags(editor){
  forgetFlags([...DRAWN]
    .filter(([flag, range]) => !range.startContainer.isConnected
      || (editor.contains(range.startContainer) && !range.toString().includes(flag.text)))
    .map(([flag]) => flag));
}

/* The turns on the screen. Only their matches are painted: thousands of
   ranges keep the engine busy. */
const SHOWN = new Set();
let watcher = null;

/* Watches the turns as they are drawn now, and paints when one comes into
   view or leaves it. */
export function watchTurns(){
  watcher ||= new IntersectionObserver(entries => {
    for (const entry of entries){
      if (entry.isIntersecting) SHOWN.add(entry.target);
      else SHOWN.delete(entry.target);
    }
    drawMatches();
  });
  watcher.disconnect();
  SHOWN.clear();
  for (const text of document.querySelectorAll("#proofTurns .proof-turn-text, #anonTurns .proof-turn-text")){
    watcher.observe(text);
  }
}

/* The number of a turn on screen. A turn of the anonymized text is
   read-only: it has no data-proof-turn. */
function turnNumber(text){
  const anonymized = text.closest("#anonTurns");
  return anonymized ? [...anonymized.children].indexOf(text.closest(".proof-turn")) : turnIndexOf(text);
}

/* The numbers of the turns on the screen. */
export function shownTurns(){
  return new Set([...SHOWN].map(turnNumber));
}

/* The first turn on the screen; the first of all when none is. */
export function firstShown(){
  const numbers = [...shownTurns()];
  return numbers.length ? Math.min(...numbers) : 0;
}

/* The range of a match on the open tab; null if its turn is not drawn. */
export function matchRange([index, from, to]){
  const turn = PROOF.turns[index];
  if (!turn) return null;
  if (currentMode() === "anonymizer"){
    const article = $("anonTurns").children[index];
    return article ? anonRange(article.querySelector(".proof-turn-text"), turn, from, to) : null;
  }
  const editor = editorOfTurn(turn.id);
  return editor ? textRange(editor, from, to) : null;
}

/* The matches are shown while the caret is in the search field. */
export function drawMatches(){
  const shown = document.activeElement === $("searchField") ? shownTurns() : new Set();
  const ranges = [], current = [];
  SEARCH.matches.forEach((match, index) => {
    const range = shown.has(match[0]) ? matchRange(match) : null;
    if (range) (index === SEARCH.current ? current : ranges).push(range);
  });
  paint("match", ranges);
  paint("match-current", current);
}

/* Marks the word the person is at, or none; gives the range marked. */
export function drawPosition(turn, word){
  const range = wordRange(turn, word, word);
  paint("position", range ? [range] : []);
  return range;
}
