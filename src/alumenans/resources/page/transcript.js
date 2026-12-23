/* The interview as the page holds it, and sending an edit. */

import {$} from "./dom.js";
import {app} from "./client.js";
import {renderBar, switchMode} from "./tabs.js";
import {SESSION} from "./session.js";
import {keepingScroll} from "./player.js";
import {changeEnd, focusTurn} from "./turn.js";
import {renderProof, scheduleCheck} from "./proofreading.js";
import {ANON, openAnonymizer, renderAnon, searchPersonalData} from "./anonymization.js";
import {toast} from "./toast.js";
import {SEARCH, search} from "./search.js";

export const PROOF = {
  duration:0,
  // The tab of the interview the application was last told of.
  stage:"",
  turns:[],
  // The letters the study's language compares as one, each with the one it is taken for.
  sameLetters:{},
  labels:new Map(),
  // The name the person gave each speaker.
  names:new Map(),
  // The flags of the last check, each with where its words are now.
  issues:[],
  checkTimer:null,
  revision:0,
  // The tab of the step undo, and redo, would take next: "" without one.
  undo:"",
  redo:"",
  loading:false,
  error:""
};

/* Takes the interview, or a change to it, as the application reports it:
   the turns that are new or different, the order of all turns, the turns
   at which a topic begins, each with its title, the speakers' names, what
   stands in front of each speaker's turns in the anonymized text, and what
   the anonymization tab shows. */
export function takeTranscript(change){
  const turns = new Map(PROOF.turns.map(turn => [turn.id, turn]));
  for (const turn of change.changed){
    turns.set(turn.id, {...turn, text:turn.words.map(word => word.text).join(" ")});
  }
  PROOF.turns = change.order.map(id => turns.get(id));
  const topics = new Map(change.topics);
  for (const turn of PROOF.turns){
    turn.topic_start = topics.has(turn.id);
    turn.topic_title = topics.get(turn.id) || "";
  }
  PROOF.revision = change.revision;
  PROOF.undo = change.undo || "";
  PROOF.redo = change.redo || "";
  PROOF.labels = new Map(change.labels);
  PROOF.names = new Map(change.names);
  // Null when the text has changed since it was searched for personal data.
  ANON.view = change.anonymization;
  placeFlags();
  if (SEARCH.query) search();
  renderBar();   // undo and redo follow what can be taken back
}

/* A flag is on a run of words of one turn. This finds where each flag's
   words are now, and drops the flags whose words are gone or no longer read
   what the flag was about. */
export function placeFlags(){
  const places = new Map();
  PROOF.turns.forEach((turn, turnIndex) => {
    turn.words.forEach((word, wordIndex) => places.set(word.id, [turnIndex, wordIndex]));
  });
  PROOF.issues = PROOF.issues.filter(issue => {
    const first = places.get(issue.span[0]);
    const last = places.get(issue.span[1]);
    if (!first || !last || first[0] !== last[0] || last[1] < first[1]) return false;
    const turn = PROOF.turns[first[0]];
    issue.turn_index = first[0];
    issue.first = first[1];
    issue.last = last[1];
    const words = turn.words.slice(first[1], last[1] + 1).map(word => word.text).join(" ");
    return words.includes(issue.text);
  });
}

/* Every edit is made by the application, which holds the transcript: the
   window says what the person did and takes back what changed. Edits go one
   at a time and in order, each on the transcript the one before it left. */
export let EDITS = Promise.resolve();

export function sendEdit(call, {check = true} = {}){
  const run = async () => {
    /* An answer that comes after the interview was let go of is of an
       interview the page no longer holds: it is not taken. */
    const held = SESSION.interview;
    const gone = () => SESSION.interview !== held;
    try {
      const reply = await call(PROOF.revision);
      if (gone()) return {ok:false, kind:"gone", error:""};
      takeTranscript(reply);
      // A decision about personal data leaves the text as it was checked.
      if (check) scheduleCheck();
      return reply;
    } catch (error){
      // A stale reply carries the whole transcript the application holds.
      if (error.kind === "stale" && !gone()){
        takeTranscript(error.reply);
        scheduleCheck();
        return error.reply;
      }
      return {ok:false, error:error.message || String(error)};
    }
  };
  EDITS = EDITS.then(run);
  return EDITS;
}

/* Undo and redo are the application's: it keeps the earlier interviews, and
   one history serves both tabs. A step made in the other tab is not taken
   back blindly: the page knows the tab of the next step (`PROOF.undo`,
   `PROOF.redo`), so the first press only goes there, a toast says why the
   person is there, and the next press undoes it there. In proofreading the
   caret goes to where the text changed. `tab` is the tab the person is in. */
export async function undoIn(tab, redo){
  // The step to take is known once the edits before this one are through.
  await EDITS;
  const where = redo ? PROOF.redo : PROOF.undo;
  if (!where) return {ok:false};
  if (where !== tab){
    if (where === "anonymization") await openAnonymizer();
    else switchMode("proofreading");
    toast(tr(redo ? "toast.redo_here" : "toast.undo_here"));
    return {ok:false};
  }
  const texts = new Map(PROOF.turns.map(turn => [turn.id, turn.text]));
  const reply = await sendEdit(() => redo ? app.interview_redo() : app.interview_undo());
  keepingScroll(renderProof);
  const changed = reply.ok && !$("proofreadingView").hidden
    ? PROOF.turns.find(turn => reply.changed.some(item => item.id === turn.id)) : null;
  if (changed) focusTurn(changed.id, changeEnd(texts.get(changed.id) || "", changed.text));
  renderAnon();
  if (!$("anonymizerView").hidden && !ANON.view) void searchPersonalData();
  return reply;
}

export function undoProof(){ return undoIn("proofreading", false); }
export function redoProof(){ return undoIn("proofreading", true); }

/* What a speaker is called in proofreading: the name the person gave, or
   a number. */
export function speakerName(speaker){
  return PROOF.names.get(speaker) || tr("speaker.n", {n: speaker});
}

export function knownSpeakers(){
  const seen = new Set(PROOF.turns.map(turn => Number(turn.speaker) || 1));
  const highest = Math.max(2, ...seen);
  // One spare number: the recording may contain a person whom the machine
  // didn't make out as a separate voice.
  return Array.from({length: highest + 1}, (_, index) => index + 1);
}
