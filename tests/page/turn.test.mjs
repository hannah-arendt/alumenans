import "./stand_in.mjs";
import {test} from "node:test";
import assert from "node:assert/strict";

const {changeEnd, fixDashes, fixQuotes} = await import("../../src/alumenans/resources/page/turn.js");

test("two hyphens typed in a row are a dash", () => {
  assert.equal(fixDashes("yes -- and no"), "yes — and no");
  assert.equal(fixDashes("--well"), "—well");
  // Three are something else, and one is a hyphen.
  assert.equal(fixDashes("a --- b, well-known"), "a --- b, well-known");
});

test("straight quotes become an opening and a closing one", () => {
  assert.equal(fixQuotes(`she said "come in" and left`), "she said «come in» and left");
  assert.equal(fixQuotes(`"Yes," he said.`), "«Yes,» he said.");
  assert.equal(fixQuotes(`("so")`), "(«so»)");
  // An apostrophe inside a word is no quote.
  assert.equal(fixQuotes("it's"), "it's");
});

test("the caret goes to where a change ends", () => {
  // A word was replaced: after the new word.
  assert.equal(changeEnd("I went to the stor today", "I went to the store today"), 19);
  // Something was taken out: where it was.
  assert.equal(changeEnd("My name is is Anna.", "My name is Anna."), 11);
  // Nothing in common: the end.
  assert.equal(changeEnd("", "Hello."), 6);
  assert.equal(changeEnd("Same.", "Same."), 5);
});
