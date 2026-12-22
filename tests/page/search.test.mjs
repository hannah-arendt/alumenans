import "./stand_in.mjs";
import {test} from "node:test";
import assert from "node:assert/strict";

const {matchFrom, matchOver} = await import("../../src/alumenans/resources/page/search.js");

// Matches as the application gives them: a turn, and a start and an end in its text.
const matches = [[0, 4, 8], [2, 0, 3], [2, 10, 13]];

test("a search starts at a match that stands at the place", () => {
  assert.equal(matchFrom(matches, 2, 10), 2);
});

test("else at the first match after the place", () => {
  assert.equal(matchFrom(matches, 1, 50), 1);
  assert.equal(matchFrom(matches, 2, 1), 2);
});

test("with none after the place, at the first match", () => {
  assert.equal(matchFrom(matches, 2, 11), 0);
});

test("with no matches, at none", () => {
  assert.equal(matchFrom([], 0, 0), -1);
});

test("the match over a given one: shorter inside it, longer around it", () => {
  // From "Serbia" to "Se": the same word stays current.
  assert.equal(matchOver(matches, [2, 10, 16]), 2);
  assert.equal(matchOver(matches, [0, 5, 6]), 0);
});

test("no match over a given one", () => {
  assert.equal(matchOver(matches, [2, 4, 9]), -1);
  assert.equal(matchOver(matches, [1, 0, 3]), -1);
});
