import "./stand_in.mjs";
import {test} from "node:test";
import assert from "node:assert/strict";

const {PLAYER, indexWords, partEnded, playerDuration, playerTime, proofAudio, seekPlayer, wordIndexAt} =
  await import("../../src/alumenans/resources/page/player.js");
const {PROOF} = await import("../../src/alumenans/resources/page/transcript.js");

// An interrupted interview: two files, one conversation.
function twoFiles(){
  PLAYER.token = "t1";
  PLAYER.parts = [{index:0, start:0, duration:100}, {index:1, start:100, duration:50}];
  PLAYER.part = 0;
  proofAudio().removeAttribute("src");
  proofAudio().currentTime = 0;
}

test("the recording is as long as its files together", () => {
  twoFiles();
  assert.equal(playerDuration(), 150);
});

test("a time in the second file is played from that file, counted from its start", () => {
  twoFiles();
  seekPlayer(120, false);
  const audio = proofAudio();
  assert.equal(PLAYER.part, 1);
  assert.equal(audio.getAttribute("src"), "/audio?v=t1&part=1&session=secret");
  // The file is told where to play from once it has loaded.
  audio.fire("loadedmetadata");
  assert.equal(audio.currentTime, 20);
  // And the time shown is that of the whole conversation again.
  assert.equal(playerTime(), 120);
});

test("the boundary between two files belongs to the second", () => {
  twoFiles();
  seekPlayer(100, false);
  assert.equal(PLAYER.part, 1);
  seekPlayer(99.5, false);
  assert.equal(PLAYER.part, 0);
});

test("the word that sounds is the last one that has begun", () => {
  PLAYER.times = [1, 2.5, 4, 4, 9];
  assert.equal(wordIndexAt(0.5), -1);
  assert.equal(wordIndexAt(1), 0);
  assert.equal(wordIndexAt(3.9), 1);
  assert.equal(wordIndexAt(4), 3);
  assert.equal(wordIndexAt(100), 4);
  PLAYER.times = [];
  assert.equal(wordIndexAt(3), -1);
});

test("the words of the interview are in one row, each knowing its turn", () => {
  PROOF.turns = [
    {id:1, words:[{start:0, end:1}, {start:1, end:2}]},
    {id:2, words:[]},
    {id:3, words:[{start:5, end:6}]},
  ];
  indexWords();
  assert.deepEqual(PLAYER.firstOf, [0, 2, 2]);
  assert.deepEqual(PLAYER.words.map(word => [word.turn, word.index]), [[0, 0], [0, 1], [2, 0]]);
  assert.deepEqual(PLAYER.times, [0, 1, 5]);
});

test("a selection that runs to the end of the file starts over there too", () => {
  twoFiles();
  const audio = proofAudio();
  seekPlayer(120, false);
  audio.fire("loadedmetadata");
  PLAYER.words = [{start:130, end:150}];
  PLAYER.loop = [0, 0];
  // The file has ended, which pauses it.
  let played = 0;
  audio.paused = true;
  audio.play = () => { played += 1; };
  partEnded();
  assert.equal(audio.currentTime, 30);
  assert.equal(played, 1);
  PLAYER.loop = null;
});
