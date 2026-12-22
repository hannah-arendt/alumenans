/* The search field in the bar: what is searched for, and where it is found. */

import {$} from "./dom.js";
import {app} from "./client.js";
import {PROOF} from "./transcript.js";
import {drawMatches, firstShown, matchRange, shownTurns, wordAt, wordSpans} from "./marks.js";
import {PLAYER, inView, keepInView, moveAlongTrack, proofAudio, wordIndexAt} from "./player.js";
import {currentMode} from "./tabs.js";

/* Each match is its turn's index and its start and end in the turn's text.
   `current` is the index of the current match, -1 when there is none.
   `asked` numbers the searches: only the reply to the last one is taken,
   as the query or the transcript may have changed since an earlier one was
   sent. */
export const SEARCH = {query:"", matches:[], current:-1, asked:0};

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

/* Searches for what is in the field, in the transcript as the application
   holds it. A search that fails finds nothing: the application logs why.
   After typing it picks the match the person sees and shows it; after an
   edit it starts at the current match, and nothing moves. */
export async function search(typed){
  SEARCH.query = $("searchField").value;
  const asked = ++SEARCH.asked;
  const before = SEARCH.matches[SEARCH.current];
  const [turn, at] = typed ? whereThePersonIs() : before || [0, 0];
  let matches = [];
  if (SEARCH.query.trim()){
    try {
      matches = (await app.interview_find(SEARCH.query)).matches;
    } catch (_error){}
  }
  if (asked !== SEARCH.asked) return;
  SEARCH.matches = matches;
  SEARCH.current = typed ? chooseMatch(matches, before, [turn, at]) : matchFrom(matches, turn, at);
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
