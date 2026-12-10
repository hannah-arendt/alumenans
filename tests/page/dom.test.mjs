import "./stand_in.mjs";
import {test} from "node:test";
import assert from "node:assert/strict";

const {esc, escAttr, formatClock} = await import("../../src/alumenans/resources/page/dom.js");

test("text put into markup cannot be markup", () => {
  assert.equal(esc(`<b>"Tom & Jerry"</b>`), `&lt;b&gt;"Tom &amp; Jerry"&lt;/b&gt;`);
  assert.equal(escAttr(`say "hi" <now>`), `say &quot;hi&quot; &lt;now&gt;`);
});

test("a time is minutes and seconds, with hours only when there are any", () => {
  assert.equal(formatClock(0), "00:00");
  assert.equal(formatClock(75.9), "01:15");
  assert.equal(formatClock(3725), "01:02:05");
  assert.equal(formatClock(-3), "00:00");
  assert.equal(formatClock("not a number"), "00:00");
});
