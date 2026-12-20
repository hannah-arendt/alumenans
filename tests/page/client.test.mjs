import "./stand_in.mjs";
import {test} from "node:test";
import assert from "node:assert/strict";

const {AppError, app} = await import("../../src/alumenans/resources/page/client.js");

// What the page says to the log, kept here.
const reported = [];
globalThis.fetch = async (_path, options) => {
  reported.push(JSON.parse(options.body).message);
};
console.error = () => {};

function application(operations){
  globalThis.window = {pywebview: {api: operations}};
  reported.length = 0;
}

test("a call gives the operation's reply", async () => {
  application({study_words: async () => ({ok: true, words: ["gizmo"]})});
  assert.deepEqual(await app.study_words(), {ok: true, words: ["gizmo"]});
  assert.deepEqual(reported, []);
});

test("the arguments reach the operation as they were given", async () => {
  let got;
  application({interview_merge: async (...given) => { got = given; return {ok: true}; }});
  await app.interview_merge(3, 7);
  assert.deepEqual(got, [3, 7]);
});

test("what the application does not do is thrown, with its kind", async () => {
  application({transcribe: async () => ({ok: false, kind: "refused", error: "Choose a recording first."})});
  await assert.rejects(app.transcribe(2), error => {
    assert.ok(error instanceof AppError);
    assert.equal(error.kind, "refused");
    assert.equal(error.message, "Choose a recording first.");
    return true;
  });
  // The application logs its own failures; the page does not say them again.
  assert.deepEqual(reported, []);
});

test("a call that could not be delivered is reported to the program's log", async () => {
  application({transcribe: async () => { throw new Error("no bridge"); }});
  await assert.rejects(app.transcribe(2), /no bridge/);
  assert.equal(reported.length, 1);
  assert.match(reported[0], /^transcribe: Error: no bridge/);
});

test("a stale reply is thrown with the interview it carries, and is nothing to report", async () => {
  const current = {ok: false, kind: "stale", revision: 5, changed: [], order: []};
  application({interview_merge: async () => current});
  await assert.rejects(app.interview_merge(1, 2), error => error.kind === "stale" && error.reply === current);
  assert.deepEqual(reported, []);
});

test("an operation the application does not have is an error before anything is asked", async () => {
  application({});
  await assert.rejects(app.no_such_operation(), error => !(error instanceof AppError));
  globalThis.window = {};
  await assert.rejects(app.study_words(), /error\.bridge_not_ready/);
});
