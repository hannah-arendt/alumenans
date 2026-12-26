/* The search field in the bar: what is searched for, and where it is found. */

import {$} from "./dom.js";
import {PROOF} from "./transcript.js";
import {drawMatches, firstShown, matchRange, shownTurns, wordAt, wordSpans} from "./marks.js";
import {PLAYER, inView, keepInView, moveAlongTrack, proofAudio, wordIndexAt} from "./player.js";
import {currentMode} from "./tabs.js";

/* Each match is its turn's index and its start and end in the turn's text.
   `current` is the index of the current match, -1 when there is none. */
export const SEARCH = {query:"", matches:[], current:-1};

/* `bare` and `normalized` are copies of the functions in text.py: a change to one is
   a change to both, and tests/test_page_logic.py compares them. They agree on
   the letters of the languages that have packs; on a few others, such as
   "ß", toLowerCase and Python's casefold differ. */
export function bare(text){
  return text.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, "");
}

export function normalized(word, sameLetters){
  word = word.toLowerCase();
  for (const [letter, same] of Object.entries(sameLetters)) word = word.replaceAll(letter, same);
  return word;
}

/* Every place where the words of the query stand in a row inside one turn.
   The query may begin and end in the middle of a word. Places do not
   overlap. */
export function findWords(turns, query, sameLetters){
  const wanted = query.split(/\s+/).map(word => normalized(bare(word), sameLetters)).filter(Boolean).join(" ");
  const found = [];
  if (!wanted) return found;
  turns.forEach((turn, index) => {
    const [compared, origin] = comparedForm(turn.text, sameLetters);
    let at = compared.indexOf(wanted);
    while (at >= 0){
      const end = at + wanted.length;
      found.push([index, origin[at], origin[end - 1] + 1]);
      at = compared.indexOf(wanted, end);
    }
  });
  return found;
}

/* A text in the form in which it is compared, its words with a space between
   them, and for each character of that form its place in the text. */
function comparedForm(text, sameLetters){
  let compared = "";
  const origin = [];
  for (const [start, end] of wordSpans(text)){
    const word = text.slice(start, end);
    const core = bare(word);
    if (!core) continue;   // a dash: the words on either side are still in a row
    if (compared){
      compared += " ";
      origin.push(start - 1);
    }
    const first = start + word.indexOf(core);
    for (let place = 0; place < core.length; place++){
      const letters = normalized(core[place], sameLetters);
      compared += letters;
      // A letter may become two.
      for (let n = 0; n < letters.length; n++) origin.push(first + place);
    }
  }
  return [compared, origin];
}

/* The first match at or after a place, a turn and a character in it, else
   the first; -1 when there are none. */
export function matchFrom(matches, turn, at){
  const found = matches.findIndex(([index, from]) => index > turn || (index === turn && from >= at));
  return found < 0 && matches.length ? 0 : found;
}

/* The match over a given one: the first in its turn that starts before its
   end and ends after its start; -1 when there is none. */
export function matchOver(matches, [turn, from, to]){
  return matches.findIndex(([index, start, end]) => index === turn && start < to && end > from);
}

function hasPosition(){
  return currentMode() === "proofreading" && PLAYER.available;
}

/* Where the person is: the start of the position's word, else the start of
   the first turn on the screen. */
function whereThePersonIs(){
  if (!hasPosition()) return [firstShown(), 0];
  const word = PLAYER.words[PLAYER.current];
  return word ? [word.turn, wordSpans(PROOF.turns[word.turn].text)[word.index][0]] : [0, 0];
}

/* The word where a match starts. */
function wordOf([turn, from]){
  return PLAYER.words[PLAYER.firstOf[turn] + wordAt(wordSpans(PROOF.turns[turn].text), from)];
}

/* The box the turns of the open tab scroll in; undefined for proofreading's,
   which `keepInView` and `inView` take by default. */
function scrollBox(){
  return currentMode() === "anonymizer" ? $("sheet") : undefined;
}

/* After typing: the match over the one that was current, if it is on the
   screen; else the first match on the screen; else the first at or after
   where the person is. */
function chooseMatch(matches, before, [turn, at]){
  const shown = shownTurns();
  const onScreen = index => {
    const range = index >= 0 && shown.has(matches[index][0]) ? matchRange(matches[index]) : null;
    return !!range && inView(range, scrollBox());
  };
  const over = before ? matchOver(matches, before) : -1;
  if (onScreen(over)) return over;
  const first = matches.findIndex((_match, index) => onScreen(index));
  return first >= 0 ? first : matchFrom(matches, turn, at);
}

/* Searches the turns for what is in the field. After typing it picks the
   match the person sees and shows it; after an edit it starts at the
   current match, and nothing moves. */
export function search(typed){
  const before = SEARCH.matches[SEARCH.current];
  SEARCH.query = $("searchField").value;
  SEARCH.matches = findWords(PROOF.turns, SEARCH.query, PROOF.sameLetters);
  SEARCH.current = typed
    ? chooseMatch(SEARCH.matches, before, whereThePersonIs())
    : matchFrom(SEARCH.matches, ...(before || [0, 0]));
  renderSearch();
  drawMatches();
  // While the audio plays, the text stays with what is heard.
  if (typed && proofAudio().paused) goToMatch();
}

/* Enter and Shift+Enter: the next or the previous match, round the ends.
   Typing showed the current match but did not go there: then Enter goes
   to it first. */
export function stepMatch(back){
  const count = SEARCH.matches.length;
  if (!count) return;
  const there = !hasPosition()
    || PLAYER.current === wordIndexAt(wordOf(SEARCH.matches[SEARCH.current]).start);
  if (back || there) SEARCH.current = (SEARCH.current + (back ? count - 1 : 1)) % count;
  renderSearch();
  drawMatches();
  goToMatch(true);
}

/* Shows the current match. Stepping to it in proofreading also moves the
   position to the word where it starts, so the audio is there. */
function goToMatch(stepped){
  const match = SEARCH.matches[SEARCH.current];
  if (!match) return;
  if (stepped && hasPosition()) return moveAlongTrack(wordOf(match).start, false);
  keepInView(matchRange(match), scrollBox());
}

export function renderSearch(){
  $("searchCount").textContent = SEARCH.query.trim()
    ? tr("search.count", {n: SEARCH.current + 1, total: SEARCH.matches.length}) : "";
}
