import {test} from "node:test";
import assert from "node:assert/strict";

const {hintsFor} = await import("../../src/alumenans/resources/page/hints.js");

const says = where => hintsFor(where).map(hint => hint.say.replace(/^hint\./, ""));

test("proofreading with nothing in focus: the audio, and the menu of a flag", () => {
  assert.deepEqual(says({tab: "proofreading", audio: true}), ["proof.play", "proof.click_word", "proof.select_words", "proof.flag_menu"]);
  // Without a recording there is nothing to play.
  assert.deepEqual(says({tab: "proofreading", audio: false}), ["proof.flag_menu"]);
});

test("proofreading with the caret in a turn: playing from it, and the keys that cut and join turns", () => {
  assert.deepEqual(says({tab: "proofreading", audio: true, caret: true}),
    ["proof.play_from_caret", "proof.split", "proof.join"]);
  assert.deepEqual(says({tab: "proofreading", audio: false, caret: true}),
    ["proof.split", "proof.join"]);
  // A Mac's keys that delete are written otherwise.
  assert.deepEqual(says({tab: "proofreading", audio: false, caret: true, mac: true}),
    ["proof.split", "proof.join_mac"]);
  // Selected words are played on repeat, and the keys do not cut or join there.
  assert.deepEqual(says({tab: "proofreading", audio: true, caret: true, selection: true}), ["proof.loop"]);
  assert.deepEqual(says({tab: "proofreading", audio: false, caret: true, selection: true}), []);
});

test("an open menu is closed first, on either tab", () => {
  assert.deepEqual(says({tab: "proofreading", audio: true, caret: true, menu: true}), ["menu.close"]);
  assert.deepEqual(says({tab: "anonymization", menu: true, group: {decided: false, fresh: 0}}), ["menu.close"]);
});

test("anonymization with nothing selected: the way to the next undecided group, and to marking by hand", () => {
  assert.deepEqual(says({tab: "anonymization", more: true}), ["anon.next", "anon.select_words", "anon.chip_menu"]);
  // With everything decided Tab has nowhere to go.
  assert.deepEqual(says({tab: "anonymization"}), ["anon.select_words", "anon.chip_menu"]);
});

test("an undecided group: every key that decides, and the way on", () => {
  assert.deepEqual(says({tab: "anonymization", more: true, group: {decided: false, fresh: 0}}),
    ["anon.mask", "anon.leave_visible", "anon.not_pd", "anon.next", "anon.deselect"]);
});

test("a decided group with new occurrences: Enter takes them in, and says how many", () => {
  const hints = hintsFor({tab: "anonymization", group: {decided: true, fresh: 3}});
  assert.deepEqual(hints.map(hint => hint.say),
    ["hint.anon.take_in", "hint.anon.leave_visible", "hint.anon.not_pd", "hint.anon.deselect"]);
  assert.equal(hints[0].n, 3);
});

test("a decided group without new occurrences: Enter has nothing to do", () => {
  assert.deepEqual(says({tab: "anonymization", group: {decided: true, fresh: 0}}),
    ["anon.leave_visible", "anon.not_pd", "anon.deselect"]);
});

test("a group left visible: Space has nothing to do either, and Tab goes on while something is undecided", () => {
  assert.deepEqual(says({tab: "anonymization", group: {decided: true, visible: true, fresh: 0}}),
    ["anon.not_pd", "anon.deselect"]);
  assert.deepEqual(says({tab: "anonymization", more: true, group: {decided: true, visible: true, fresh: 0}}),
    ["anon.not_pd", "anon.next", "anon.deselect"]);
});

test("a group with a speaker's name cannot be thrown out", () => {
  assert.deepEqual(says({tab: "anonymization", more: true, group: {decided: false, fresh: 0, speaker: true}}),
    ["anon.mask", "anon.leave_visible", "anon.next", "anon.deselect"]);
});

test("typing a pseudonym or a name: Enter saves, Esc leaves it as it was", () => {
  assert.deepEqual(says({tab: "anonymization", field: true, group: {decided: false, fresh: 0}}),
    ["anon.save_field", "anon.leave_field"]);
});

test("the other tabs have no hints", () => {
  assert.deepEqual(hintsFor({tab: "study"}), []);
  assert.deepEqual(hintsFor({tab: "export"}), []);
});

test("in the search field: stepping through the matches, and leaving the field, on either tab", () => {
  // Not the audio's Esc: in the field Esc only leaves it.
  assert.deepEqual(says({tab: "proofreading", audio: true, search: true}), ["search.step", "search.leave"]);
  assert.deepEqual(says({tab: "anonymization", more: true, search: true}), ["search.step", "search.leave"]);
});
