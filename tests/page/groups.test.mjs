import "./stand_in.mjs";
import {test} from "node:test";
import assert from "node:assert/strict";

const {
  baseCategory, enterCommand, filedUnder, hasFree, lookOf, lookOfGroup, nextUndecided, placesByWord, typedCommand,
} = await import("../../src/alumenans/resources/page/groups.js");

const words = (first, last, fixed) => ({key: `w${first}-${last}`, span: [first, last], speaker: null, fixed});
const group = (key, at, decision, places, more = {}) => ({key, at, decision, places, pseudonym: "Person 1", ...more});

test("a category the key does not know is filed under what it knows", () => {
  assert.equal(baseCategory("place:city"), "place");
  assert.equal(baseCategory("money"), "other");
  assert.equal(filedUnder("place:city"), "place:city");
  assert.equal(filedUnder("place:planet"), "place");
  assert.equal(filedUnder(""), "other");
});

test("a place looks free until it is fixed, then as its group was decided", () => {
  const saved = group("e1", [0, 1], "visible", [words(1, 1, true), words(5, 5, false)]);
  assert.deepEqual(saved.places.map(place => lookOf(saved, place)), ["visible", "free"]);
  assert.equal(lookOfGroup(saved), "visible");
  assert.equal(lookOfGroup(group("w1-1", [0, 1], null, [words(1, 1, false)])), "free");
});

test("the next undecided group is the first after a point of the text, else the first of all", () => {
  const groups = [
    group("w1-1", [0, 0], null, [words(1, 1, false)]),
    group("e1", [0, 3], "masked", [words(4, 4, true)]),
    group("e2", [1, 2], "masked", [words(9, 9, true), words(12, 12, false)]),
    group("w14-14", [2, 0], null, [words(14, 14, false)]),
  ];
  assert.deepEqual(groups.map(hasFree), [true, false, true, true]);
  assert.equal(nextUndecided(groups, null).key, "w1-1");
  assert.equal(nextUndecided(groups, [0, 0]).key, "e2");
  assert.equal(nextUndecided(groups, [1, 2]).key, "w14-14");
  assert.equal(nextUndecided(groups, [2, 0]).key, "w1-1");
  assert.equal(nextUndecided(groups.slice(1, 2), [0, 0]), null);
});

test("Enter masks a group nobody saved, takes new places in, and changes no decision", () => {
  assert.equal(enterCommand(group("w1-1", [0, 0], null, [words(1, 1, false)])), "mask");
  assert.equal(enterCommand(group("e1", [0, 0], "visible", [words(1, 1, true), words(3, 3, false)])), "take_in");
  assert.equal(enterCommand(group("e1", [0, 0], "visible", [words(1, 1, true)])), null);
  assert.equal(enterCommand(group("e1", [0, 0], "masked", [words(1, 1, true)])), null);
});

test("a typed pseudonym masks, an emptied one leaves visible, the same one does nothing", () => {
  const free = group("w1-1", [0, 0], null, [words(1, 1, false)]);
  const masked = group("e1", [0, 0], "masked", [words(1, 1, true)]);
  const visible = group("e1", [0, 0], "visible", [words(1, 1, true)]);
  assert.equal(typedCommand(free, " "), null);
  assert.equal(typedCommand(free, "Person 1"), "mask");
  assert.equal(typedCommand(masked, " Person 1 "), null);
  assert.equal(typedCommand(masked, "The neighbour"), "mask");
  assert.equal(typedCommand(masked, ""), "visible");
  assert.equal(typedCommand(visible, ""), null);
  assert.equal(typedCommand(visible, "Person 1"), "mask");
  // A masked group with a new place: the same pseudonym takes the place in.
  assert.equal(typedCommand({...masked, places: [words(1, 1, true), words(4, 4, false)]}, "Person 1"), "mask");
});

test("a word belongs to the fixed place where a free one lies over it", () => {
  const short = words(2, 2, true);
  const long = words(2, 3, false);
  const groups = [group("e1", [0, 1], "masked", [short, long])];
  const found = placesByWord(groups, span => span[0] === span[1] ? [span[0]] : [span[0], span[1]]);
  assert.equal(found.get(2).place, short);
  assert.equal(found.get(3).place, long);
  assert.equal(found.get(1), undefined);
});
