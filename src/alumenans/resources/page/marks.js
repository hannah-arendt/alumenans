/* Marks on the words of the turns: the flags and the position. The text
   itself is not touched: the page names ranges of it and the engine paints
   them, so nothing happens to the caret of a person who is typing. */

import {PROOF} from "./transcript.js";
import {editorOfTurn} from "./turn.js";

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

/* The range of words `first` to `last` of a turn, as its text stands on
   the screen; null if the turn is not drawn or has no such words. */
function wordRange(turn, first, last){
  const editor = turn ? editorOfTurn(turn.id) : null;
  if (!editor) return null;
  const spans = wordSpans(editor.textContent);
  if (!spans[first]) return null;
  const range = document.createRange();
  range.setStart(...pointAt(editor, spans[first][0]));
  range.setEnd(...pointAt(editor, spans[Math.min(last, spans.length - 1)][1]));
  return range;
}

function paint(name, ranges){
  // An engine without highlights shows the text without the marks.
  if (!globalThis.CSS || !CSS.highlights) return;
  if (ranges.length) CSS.highlights.set(name, new Highlight(...ranges));
  else CSS.highlights.delete(name);
}

/* How a flag looks says how sure the program is that the words are wrong,
   in three steps; why it thinks so is in the flag's menu. */
const FLAG_LOOKS = ["flag-faint", "flag-plain", "flag-strong"];

export function flagLook(score){
  return FLAG_LOOKS[score < 0.3 ? 0 : score < 0.7 ? 1 : 2];
}

export function drawFlags(){
  const ranges = new Map(FLAG_LOOKS.map(look => [look, []]));
  for (const flag of PROOF.issues){
    const range = wordRange(PROOF.turns[flag.turn_index], flag.first, flag.last);
    if (range) ranges.get(flagLook(flag.score)).push(range);
  }
  for (const [look, found] of ranges) paint(look, found);
}

/* Marks the word the person is at, or none; gives the range marked. */
export function drawPosition(turn, word){
  const range = wordRange(turn, word, word);
  paint("position", range ? [range] : []);
  return range;
}
