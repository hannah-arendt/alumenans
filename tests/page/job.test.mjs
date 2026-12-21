import "./stand_in.mjs";
import {test} from "node:test";
import assert from "node:assert/strict";

const {elapsed, shownPercent} = await import("../../src/alumenans/resources/page/job.js");

test("the bar is filled as far as the job says, and not at all before it says", () => {
  assert.equal(shownPercent({fraction: 0.254}), 25);
  assert.equal(shownPercent({fraction: 0}), 0);
  assert.equal(shownPercent({fraction: 1.7}), 100);
  assert.equal(shownPercent({fraction: null}), null);
  assert.equal(shownPercent(null), null);
});

test("the clock counts from the start of the job, and stands at zero before it", () => {
  assert.equal(elapsed({started_at: 100}, 175.5), 75.5);
  assert.equal(elapsed({started_at: 100}, 90), 0);
  assert.equal(elapsed({started_at: null}, 175), 0);
  assert.equal(elapsed(null, 175), 0);
});
