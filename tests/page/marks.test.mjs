import "./stand_in.mjs";
import {test} from "node:test";
import assert from "node:assert/strict";

const {flagLook, wordAt, wordSpans, wordsBetween} =
  await import("../../src/alumenans/resources/page/marks.js");

//             0123456789012345
const spans = wordSpans("My  name is Anna.");

test("the words of a text are its runs between spaces", () => {
  assert.deepEqual(spans, [[0, 2], [4, 8], [9, 11], [12, 17]]);
  assert.deepEqual(wordSpans("  "), []);
});

test("a caret is at the word it is in or touches, else at the next one", () => {
  assert.equal(wordAt(spans, 0), 0);
  assert.equal(wordAt(spans, 2), 0);    // right after "My"
  assert.equal(wordAt(spans, 3), 1);    // in the spaces before "name"
  assert.equal(wordAt(spans, 6), 1);
  assert.equal(wordAt(spans, 17), 3);
  // After the last word, typing has left a space: still the last word.
  assert.equal(wordAt(wordSpans("My name "), 8), 1);
  assert.equal(wordAt([], 0), -1);
});

test("a selection is the words it holds a letter of", () => {
  assert.deepEqual(wordsBetween(spans, 5, 10), [1, 2]);
  // Its edges may lie in the spaces around the words.
  assert.deepEqual(wordsBetween(spans, 2, 9), [1, 1]);
  assert.deepEqual(wordsBetween(spans, 0, 17), [0, 3]);
  assert.equal(wordsBetween(spans, 2, 4), null);
});

test("a flag is dotted at the lowest score and solid above it", () => {
  assert.deepEqual([0.25, 0.5, 0.9].map(flagLook), ["flag-faint", "flag-plain", "flag-plain"]);
});
