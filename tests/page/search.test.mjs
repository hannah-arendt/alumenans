import "./stand_in.mjs";
import {test} from "node:test";
import assert from "node:assert/strict";

const {findWords, matchFrom, matchOver} = await import("../../src/alumenans/resources/page/search.js");

// Matches as findWords gives them: a turn, and a start and an end in its text.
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

/* The text of each place found, in turns of these texts. */
function found(query, ...texts){
  const turns = texts.map(text => ({text}));
  return findWords(turns, query, {"ä": "a"}).map(([turn, from, to]) => texts[turn].slice(from, to));
}

test("case, letters compared as one and punctuation do not count", () => {
  assert.deepEqual(found("märta", "Marta, hello.", "«MÄRTA»"), ["Marta", "MÄRTA"]);
});

test("every part of a word that matches is found", () => {
  assert.deepEqual(found("an", "Banana and tea"), ["an", "an", "an"]);
});

test("several words are found in a row inside one turn, also across a dash", () => {
  assert.deepEqual(found("anna sa", "Anna, said Anna", "said Anna so said"), ["Anna, sa"]);
  assert.deepEqual(found("anna — sa", "Anna, said"), ["Anna, sa"]);
  assert.deepEqual(found("anna sa", "Anna — said"), ["Anna — sa"]);
});

test("places do not overlap", () => {
  assert.deepEqual(found("no no", "No no no no no"), ["No no", "no no"]);
});

test("a query without a letter or a digit finds nothing", () => {
  for (const query of ["", " ", "—"]) assert.deepEqual(found(query, "Anna — said"), []);
});

test("a match after an emoji is where the page counts it", () => {
  assert.deepEqual(found("anna", "😀 Anna"), ["Anna"]);
});
