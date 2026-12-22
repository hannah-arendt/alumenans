/* The audio, and the position: the one word the person is at. */

import {$, formatClock, isTypingTarget} from "./dom.js";
import {SESSION} from "./client.js";
import {PROOF} from "./transcript.js";
import {drawPosition, wordSpans} from "./marks.js";
import {editorOfTurn, focusTurn, selectedWords} from "./turn.js";

/* There is one position, and the text and the audio share it. While the
   audio plays, the position is the word that sounds. While it does not,
   it is the word the caret is at, and the audio waits at that word's
   start. Playback starts only when the person asks, and stops when they
   touch the text. A selection is played over and over. */
export const PLAYER = {
  available:false,
  token:"",
  parts:[],
  part:0,
  rate:1,
  frame:0,
  // Every word of the interview in order: its turn's index, its index in
  // the turn, when it starts and ends. `times` are the starts, and
  // `firstOf` is where each turn's words begin.
  words:[],
  times:[],
  firstOf:[],
  // The position, as an index into `words`; -1 before the first word.
  current:-1,
  // The first and the last word of what is played over and over, or null.
  loop:null
};

export function proofAudio(){
  return $("proofAudio");
}

export function indexWords(){
  PLAYER.words = [];
  PLAYER.firstOf = [];
  PROOF.turns.forEach((turn, turnIndex) => {
    PLAYER.firstOf.push(PLAYER.words.length);
    turn.words.forEach((word, index) => {
      PLAYER.words.push({turn:turnIndex, index, start:word.start, end:word.end});
    });
  });
  PLAYER.times = PLAYER.words.map(word => word.start);
}

/* An interrupted interview lies in several files, but the conversation in them is one.
   The player shows the running time of the whole recording and switches
   files underneath: a person has no need to remember that «Татьяна2» started at
   minute 47 — they simply move the slider further. */
function partSource(index){
  return `/audio?v=${encodeURIComponent(PLAYER.token)}&part=${index}&session=${encodeURIComponent(SESSION)}`;
}

function playerPart(seconds){
  let choice = PLAYER.parts[0] || {index:0, start:0, duration:0};
  for (const part of PLAYER.parts){
    if (seconds + 0.001 >= part.start) choice = part; else break;
  }
  return choice;
}

export function playerDuration(){
  if (PLAYER.parts.length){
    const lastPart = PLAYER.parts[PLAYER.parts.length - 1];
    return lastPart.start + lastPart.duration;
  }
  const audio = proofAudio();
  return Number.isFinite(audio.duration) && audio.duration > 0
    ? audio.duration
    : (PROOF.duration || 0);
}

export function playerTime(){
  const part = PLAYER.parts[PLAYER.part];
  return (part ? part.start : 0) + (proofAudio().currentTime || 0);
}

export function seekPlayer(seconds, autoplay){
  const audio = proofAudio();
  const target = Math.max(0, Number(seconds) || 0);
  const part = playerPart(target);
  const inside = Math.max(0, target - (part.start || 0));
  // After its end the audio is paused, and a loop goes on from its start.
  const place = () => {
    audio.currentTime = inside;
    if (autoplay && audio.paused){
      const playing = audio.play();
      if (playing && typeof playing.catch === "function") playing.catch(() => {});
    }
  };
  if (part.index !== PLAYER.part || !audio.getAttribute("src")){
    PLAYER.part = part.index;
    audio.setAttribute("src", partSource(part.index));
    audio.load();
    audio.playbackRate = PLAYER.rate;
    audio.addEventListener("loadedmetadata", place, {once:true});
    return;
  }
  place();
}

export function attachProofAudio(token, parts){
  const audio = proofAudio();
  PLAYER.available = !!token;
  PLAYER.token = token || "";
  PLAYER.parts = (parts || []).map((part, partIndex) => ({
    index: Number(part.index ?? partIndex),
    start: Number(part.start) || 0,
    duration: Number(part.duration) || 0,
    name: part.name || ""
  }));
  if (PLAYER.available && !PLAYER.parts.length){
    PLAYER.parts = [{index:0, start:0, duration:PROOF.duration || 0, name:""}];
  }
  PLAYER.part = 0;
  $("proofPlayer").hidden = !PLAYER.available;
  if (!PLAYER.available){
    audio.removeAttribute("src");
    audio.load();
    return;
  }
  const source = partSource(0);
  if (audio.getAttribute("src") !== source){
    audio.setAttribute("src", source);
    audio.load();
    audio.playbackRate = PLAYER.rate;
  }
}

export function wordIndexAt(seconds){
  const times = PLAYER.times;
  if (!times.length || seconds < times[0]) return -1;
  let low = 0, high = times.length - 1, found = -1;
  while (low <= high){
    const middle = (low + high) >> 1;
    if (times[middle] <= seconds){
      found = middle;
      low = middle + 1;
    } else {
      high = middle - 1;
    }
  }
  return found;
}

function proofScroller(){
  return document.querySelector(".proof-main");
}

/* Re-rendering the turns resets the scroll position, and that determines where
   the person is looking. Any edit that doesn't change the place of work must preserve it. */
export function keepingScroll(action){
  const container = proofScroller();
  const position = container ? container.scrollTop : 0;
  action();
  if (container) container.scrollTop = position;
}

/* Puts the target spot roughly in the middle of the screen. scrollIntoView won't
   do here: the player hangs above the text, and the element slides under it or down. */
export function centerInProof(node){
  const container = proofScroller();
  if (!container || !node) return;
  const offset =
    node.getBoundingClientRect().top - container.getBoundingClientRect().top;
  container.scrollTop += offset - container.clientHeight / 2;
}

/* Whether a range is on the screen of `container`, away from its edges. */
export function inView(range, container = proofScroller()){
  const bounds = range.getBoundingClientRect();
  const frame = container.getBoundingClientRect();
  return bounds.top >= frame.top + 70 && bounds.bottom <= frame.bottom - 70;
}

/* Scrolls `container` to a range only when the range has left the screen:
   otherwise the text jerks under the eyes of a person who is reading. */
export function keepInView(range, container = proofScroller()){
  if (!container || !range || inView(range, container)) return;
  const offset = range.getBoundingClientRect().top - container.getBoundingClientRect().top;
  container.scrollTop += offset - container.clientHeight / 2;
}

/* Marks the word of the position, and its turn. Gives the range marked. */
function drawCurrent(){
  const word = PLAYER.available ? PLAYER.words[PLAYER.current] : null;
  const range = drawPosition(word ? PROOF.turns[word.turn] : null, word ? word.index : -1);
  const editor = word ? editorOfTurn(PROOF.turns[word.turn].id) : null;
  const turn = editor ? editor.closest(".proof-turn") : null;
  document.querySelectorAll(".proof-turn.sounding").forEach(other => {
    if (other !== turn) other.classList.remove("sounding");
  });
  if (turn) turn.classList.add("sounding");
  return range;
}

/* The position is where the caret is: called when the caret has moved and
   when the turns were drawn again. Without a caret in a turn, it is where
   the audio is. */
export function followCaret(){
  if (!PLAYER.available) return;
  if (!proofAudio().paused){
    // The turns were drawn again while the audio plays: the caret has not moved.
    drawCurrent();
    return;
  }
  const chosen = selectedWords();
  if (chosen){
    const first = PLAYER.firstOf[chosen.turn] + chosen.first;
    const last = PLAYER.firstOf[chosen.turn] + chosen.last;
    PLAYER.loop = window.getSelection().isCollapsed ? null : [first, last];
    if (first !== PLAYER.current){
      PLAYER.current = first;
      seekPlayer(PLAYER.words[first].start);
      renderPlayerState();
    }
  } else {
    PLAYER.loop = null;
    PLAYER.current = wordIndexAt(playerTime());
  }
  drawCurrent();
}

/* Puts the caret at the start of the position's word, unless the person
   is typing in some other field. */
function caretToCurrent(){
  const word = PLAYER.words[PLAYER.current];
  const active = document.activeElement;
  if (!word || (isTypingTarget(active) && !active.closest("#proofTurns .proof-turn-text"))) return;
  const turn = PROOF.turns[word.turn];
  const editor = editorOfTurn(turn.id);
  const span = editor ? wordSpans(editor.textContent)[word.index] : null;
  // The page does not move: the word that sounds is kept on the screen already.
  if (span) focusTurn(turn.id, span[0], false);
}

export function renderPlayerState(){
  const audio = proofAudio();
  const duration = playerDuration();
  const now = playerTime();
  // While it plays the button shows a pause, and the caret is hidden: the
  // mark is what moves.
  $("btnProofPlay").classList.toggle("playing", !audio.paused);
  $("proofTurns").classList.toggle("playing", !audio.paused);
  $("proofPlayerTime").textContent =
    `${formatClock(now)} / ${formatClock(duration)}`;
  const track = $("proofPlayerTrack");
  if (document.activeElement !== track){
    track.value = String(duration ? Math.round(now / duration * 1000) : 0);
  }
}

function playerFrame(){
  const audio = proofAudio();
  if (!audio.paused){
    const last = PLAYER.loop ? PLAYER.words[PLAYER.loop[1]] : null;
    if (last && playerTime() >= last.end) seekPlayer(PLAYER.words[PLAYER.loop[0]].start, true);
    const index = wordIndexAt(playerTime());
    if (index !== PLAYER.current){
      PLAYER.current = index;
      keepInView(drawCurrent());
    }
  }
  renderPlayerState();
  PLAYER.frame = audio.paused ? 0 : requestAnimationFrame(playerFrame);
}

export function startPlayerFrames(){
  if (PLAYER.frame) cancelAnimationFrame(PLAYER.frame);
  PLAYER.frame = requestAnimationFrame(playerFrame);
}

/* Plays from the start of the position's word, so that a word cut by a
   pause is heard whole; in a silence after the word, from where the audio
   is. A selection is played from its first word. */
export function play(){
  if (!PLAYER.available) return;
  const audio = proofAudio();
  const word = PLAYER.words[PLAYER.loop ? PLAYER.loop[0] : PLAYER.current];
  if (word && (PLAYER.loop || playerTime() <= word.end)) seekPlayer(word.start, true);
  audio.playbackRate = PLAYER.rate;
  const started = audio.play();
  if (started && typeof started.catch === "function") started.catch(() => {});
  startPlayerFrames();
}

/* Stops, and the caret goes to the word that was sounding. A selection
   that was being played stays as it is. */
export function pause(){
  proofAudio().pause();
  if (!PLAYER.loop) caretToCurrent();
  renderPlayerState();
}

export function togglePlayback(){
  if (!PLAYER.available) return;
  if (proofAudio().paused) play(); else pause();
}

/* The person drags the track, or goes to a match of the search: the
   position is the word that sounds there. The caret follows when they let
   go of the track (`settled`), not while it is in their hand. */
export function moveAlongTrack(seconds, settled){
  proofAudio().pause();
  seekPlayer(seconds);
  PLAYER.loop = null;
  PLAYER.current = wordIndexAt(seconds);
  keepInView(drawCurrent());
  if (settled) caretToCurrent();
  renderPlayerState();
}

/* A part has ended. A selection starts over; otherwise the conversation
   goes on in the next file. */
export function partEnded(){
  const nextPart = PLAYER.parts[PLAYER.part + 1];
  if (PLAYER.loop) seekPlayer(PLAYER.words[PLAYER.loop[0]].start, true);
  else if (nextPart) seekPlayer(nextPart.start, true);
}
