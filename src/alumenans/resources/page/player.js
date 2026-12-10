/* The audio, and which word is playing. */

import {$, formatClock} from "./dom.js";
import {SESSION} from "./client.js";
import {PROOF} from "./transcript.js";

/* We have both the recording and the time of every word. So instead of asking
   a person to correct a word they can't hear, we can let them hear that
   word: a click puts playback at exactly the right second. */
/* A single word torn out of the flow is almost unrecognisable by ear: the ear
   recognises a word by what came before it. So the marks stay per-word —
   otherwise you can't hit the right spot in a forty-minute monologue — but what
   plays is always a meaningful segment. Which one, the person chooses. */
export const PHRASE_GAP = 1.2;        // a pause after which a phrase is considered new
export const PHRASE_LIMIT = 22;       // cap on phrase length, seconds
const PLAY_TAIL = 0.18;        // don't cut off the last sound

export const PLAYER = {
  available:false,
  token:"",
  parts:[],
  part:0,
  times:[],
  nodes:[],
  current:-1,
  rate:1,
  frame:0,
  stopAt:null,
  lastRange:null
};

export function proofAudio(){
  return $("proofAudio");
}

export function indexPlayableWords(){
  PLAYER.nodes = [...document.querySelectorAll("#proofTurns .pw")];
  PLAYER.times = PLAYER.nodes.map(node => Number(node.dataset.t) || 0);
  PLAYER.current = -1;
  $("btnProofRepeat").disabled = !PLAYER.lastRange;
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
  if (part.index !== PLAYER.part || !audio.getAttribute("src")){
    PLAYER.part = part.index;
    audio.setAttribute("src", partSource(part.index));
    audio.load();
    audio.playbackRate = PLAYER.rate;
    audio.addEventListener("loadedmetadata", () => {
      audio.currentTime = inside;
      if (autoplay){
        const playing = audio.play();
        if (playing && typeof playing.catch === "function") playing.catch(() => {});
      }
    }, {once:true});
    return;
  }
  audio.currentTime = inside;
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

function scrollWordIntoView(node){
  const container = proofScroller();
  if (!container) return;
  const bounds = node.getBoundingClientRect();
  const frame = container.getBoundingClientRect();
  if (bounds.top >= frame.top + 70 && bounds.bottom <= frame.bottom - 70) return;
  centerInProof(node);
}

export function highlightCurrentWord(){
  const audio = proofAudio();
  const index = wordIndexAt(playerTime());
  if (index === PLAYER.current) return;
  const previous = PLAYER.nodes[PLAYER.current];
  if (previous){
    previous.classList.remove("now");
    const turn = previous.closest(".proof-turn");
    if (turn) turn.classList.remove("sounding");
  }
  PLAYER.current = index;
  const node = PLAYER.nodes[index];
  if (!node) return;
  node.classList.add("now");
  const turn = node.closest(".proof-turn");
  if (turn) turn.classList.add("sounding");
  // Follow the audio only if it has left the screen: otherwise the text jerks
  // under the hands of a person who is reading at that moment.
  scrollWordIntoView(node);
}

export function renderPlayerState(){
  const audio = proofAudio();
  const duration = playerDuration();
  const now = playerTime();
  $("btnProofPlay").textContent = audio.paused ? tr("player.play") : tr("player.pause");
  $("proofPlayerTime").textContent =
    `${formatClock(now)} / ${formatClock(duration)}`;
  const track = $("proofPlayerTrack");
  if (document.activeElement !== track){
    track.value = String(duration ? Math.round(now / duration * 1000) : 0);
  }
}

function playerFrame(){
  const audio = proofAudio();
  if (PLAYER.stopAt !== null && playerTime() >= PLAYER.stopAt){
    audio.pause();
    PLAYER.stopAt = null;
  }
  highlightCurrentWord();
  renderPlayerState();
  PLAYER.frame = audio.paused ? 0 : requestAnimationFrame(playerFrame);
}

export function startPlayerFrames(){
  if (PLAYER.frame) cancelAnimationFrame(PLAYER.frame);
  PLAYER.frame = requestAnimationFrame(playerFrame);
}

export function playRange(from, until){
  if (!PLAYER.available) return;
  const audio = proofAudio();
  const start = Math.max(0, Number(from) || 0);
  const stop = Number(until);
  PLAYER.stopAt = Number.isFinite(stop) && stop > start ? stop + PLAY_TAIL : null;
  PLAYER.lastRange = [start, PLAYER.stopAt === null ? null : stop];
  $("btnProofRepeat").disabled = false;
  audio.playbackRate = PLAYER.rate;
  seekPlayer(start, true);
  const started = audio.play();
  if (started && typeof started.catch === "function") started.catch(() => {});
  startPlayerFrames();
}

export function playFrom(seconds){
  playRange(seconds, null);
}

export function playProofTurn(index){
  const turn = PROOF.turns[index];
  if (!PLAYER.available || !turn) return;
  playRange(turn.start, turn.end);
}

export function repeatLastRange(){
  if (!PLAYER.lastRange) return;
  playRange(PLAYER.lastRange[0], PLAYER.lastRange[1]);
}

export function toggleProofPlayback(){
  if (!PLAYER.available) return;
  const audio = proofAudio();
  if (audio.paused){
    // Resume keeps listening onward: the person has already heard the segment and wants
    // the continuation, not a repeat of the same phrase.
    PLAYER.stopAt = null;
    audio.playbackRate = PLAYER.rate;
    const started = audio.play();
    if (started && typeof started.catch === "function") started.catch(() => {});
    startPlayerFrames();
  } else {
    audio.pause();
  }
  renderPlayerState();
}

export function nudgeProofPlayback(seconds){
  if (!PLAYER.available) return;
  seekPlayer(playerTime() + seconds);
  highlightCurrentWord();
  renderPlayerState();
}
