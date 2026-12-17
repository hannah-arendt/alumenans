import "./stand_in.mjs";
import {test} from "node:test";
import assert from "node:assert/strict";

const {AppError} = await import("../../src/alumenans/resources/page/client.js");
const {PROOF, placeFlags, sendEdit, takeTranscript} = await import("../../src/alumenans/resources/page/transcript.js");
const {ANON} = await import("../../src/alumenans/resources/page/anonymization.js");

const word = (id, text, start) => ({id, text, start});
const turn = (id, speaker, ...words) => ({id, speaker, words});

/* The interview as the application tells it whole: every turn is "changed". */
function whole(revision, turns, more = {}){
  return {
    revision, changed: turns, order: turns.map(item => item.id), topics: [], labels: [],
    can_undo: false, can_redo: false, anonymization: null, ...more
  };
}

function start(){
  PROOF.turns = [];
  PROOF.issues = [];
  takeTranscript(whole(0, [
    turn(1, 1, word(1, "What", 0), word(2, "is", 1), word(3, "your", 2), word(4, "name?", 3)),
    turn(2, 2, word(5, "My", 10), word(6, "name", 11), word(7, "is", 12), word(8, "Anna.", 13)),
  ]));
}

// An edit of the text asks for a check shortly after; nothing here waits for it.
const settle = () => clearTimeout(PROOF.checkTimer);

test("the whole interview is taken as its turns, each with its text", () => {
  start();
  assert.deepEqual(PROOF.turns.map(item => [item.id, item.text]), [[1, "What is your name?"], [2, "My name is Anna."]]);
  assert.equal(PROOF.revision, 0);
});

test("a change is the turns that differ and the order of all of them", () => {
  start();
  // The second turn was split: it is shorter, and a third follows it.
  takeTranscript({
    revision: 1,
    changed: [turn(2, 2, word(5, "My", 10), word(6, "name", 11)), turn(3, 2, word(7, "is", 12), word(8, "Anna.", 13))],
    order: [1, 2, 3], topics: [[3, "Her name"]], labels: [[2, "Speaker 2"]],
    can_undo: true, can_redo: false, anonymization: null,
  });
  assert.deepEqual(PROOF.turns.map(item => item.text), ["What is your name?", "My name", "is Anna."]);
  // The turn that did not change is the one the page already had.
  assert.equal(PROOF.turns[0].words.length, 4);
  assert.deepEqual(PROOF.turns.map(item => [item.topic_start, item.topic_title]), [[false, ""], [false, ""], [true, "Her name"]]);
  assert.deepEqual([PROOF.revision, PROOF.canUndo, PROOF.labels.get(2)], [1, true, "Speaker 2"]);
});

test("a turn that is no longer in the order is gone", () => {
  start();
  takeTranscript({...whole(1, []), order: [2]});
  assert.deepEqual(PROOF.turns.map(item => item.id), [2]);
});

test("what the anonymization tab shows comes with the interview, or is dropped with it", () => {
  start();
  takeTranscript({...whole(1, []), order: [1, 2], anonymization: {suggestions: []}});
  assert.deepEqual(ANON.view, {suggestions: []});
  // Null: the text has changed since it was searched.
  takeTranscript({...whole(2, []), order: [1, 2]});
  assert.equal(ANON.view, null);
});

test("a flag follows its words, and is dropped when they are gone or read otherwise", () => {
  start();
  PROOF.issues = [
    {id: "a", span: [8, 8], text: "Anna"},
    {id: "b", span: [3, 4], text: "your name"},
    {id: "c", span: [4, 5], text: "name? My"},   // across two turns: no flag is
  ];
  placeFlags();
  assert.deepEqual(PROOF.issues.map(item => [item.id, item.turn_index, item.first, item.last]),
                   [["a", 1, 3, 3], ["b", 0, 2, 3]]);

  // The first turn goes: the flag in the second is now in the first shown.
  takeTranscript({...whole(1, []), order: [2]});
  assert.deepEqual(PROOF.issues.map(item => [item.id, item.turn_index]), [["a", 0]]);

  // Its word is typed over: what the flag was about is not there any more.
  takeTranscript({...whole(2, [turn(2, 2, word(5, "My", 10), word(6, "name", 11), word(7, "is", 12), word(8, "Hanna.", 13))]), order: [2]});
  assert.deepEqual(PROOF.issues, []);
});

test("an edit's reply is applied before the edit is over", async () => {
  start();
  const reply = await sendEdit(async revision => {
    assert.equal(revision, 0);
    return {ok: true, ...whole(1, [turn(2, 2, word(5, "Mine.", 10))]), order: [1, 2]};
  }, {check: false});
  assert.equal(reply.ok, true);
  assert.deepEqual([PROOF.revision, PROOF.turns[1].text], [1, "Mine."]);
});

test("edits go one at a time, each on what the one before it left", async () => {
  start();
  const seen = [];
  const edit = text => sendEdit(async revision => {
    seen.push(revision);
    await new Promise(done => setTimeout(done, text === "first" ? 20 : 0));
    return {ok: true, ...whole(revision + 1, [turn(2, 2, word(5, text, 10))]), order: [1, 2]};
  }, {check: false});
  await Promise.all([edit("first"), edit("second")]);
  assert.deepEqual(seen, [0, 1]);
  assert.equal(PROOF.turns[1].text, "second");
});

test("a stale edit brings the page up to date and is not an error", async () => {
  start();
  const current = {ok: false, kind: "stale", ...whole(7, [turn(9, 1, word(20, "Later.", 0))])};
  const reply = await sendEdit(async () => { throw new AppError(current); });
  settle();
  assert.equal(reply, current);
  assert.deepEqual([PROOF.revision, PROOF.turns.map(item => item.text)], [7, ["Later."]]);
});

test("an edit that is refused changes nothing and says why", async () => {
  start();
  const reply = await sendEdit(async () => { throw new AppError({ok: false, kind: "refused", error: "Not here."}); });
  assert.deepEqual(reply, {ok: false, error: "Not here."});
  assert.deepEqual([PROOF.revision, PROOF.turns.length], [0, 2]);
});

test("an answer that comes after the interview was let go of is not taken", async () => {
  const {SESSION} = await import("../../src/alumenans/resources/page/session.js");
  start();
  SESSION.interview = "one.interview.alumenans";
  const late = await sendEdit(async () => {
    // Meanwhile the person chose another recording, and the page let the interview go.
    SESSION.interview = "";
    return {ok: true, ...whole(1, [], {order: [1, 2, 3]})};
  });
  assert.equal(late.ok, false);
  assert.equal(late.kind, "gone");
  assert.deepEqual([PROOF.revision, PROOF.turns.length], [0, 2]);
  settle();
});
