/* Switching between the three tabs. */

import {$} from "./dom.js";
import {SESSION} from "./session.js";
import {PROOF} from "./transcript.js";
import {attachProofAudio, proofAudio} from "./player.js";
import {ensureAnonymizerReady} from "./anonymization.js";

export function switchMode(mode){
  if (mode !== "transcriber" && SESSION.view.state === "transcribing"){
    $("transcribeError").textContent = tr("transcribe.wait_or_stop");
    return false;
  }
  // The other two tabs are of an interview: without one there is nothing in them.
  if (mode !== "transcriber" && !PROOF.turns.length) return false;
  const transcriber = mode === "transcriber";
  const proofreading = mode === "proofreading";
  const anonymizer = mode === "anonymizer";
  $("transcriberView").hidden = !transcriber;
  $("proofreadingView").hidden = !proofreading;
  $("anonymizerView").hidden = !anonymizer;
  $("tabTranscriber").classList.toggle("active", transcriber);
  $("tabProofreading").classList.toggle("active", proofreading);
  $("tabAnonymizer").classList.toggle("active", anonymizer);
  $("tabTranscriber").setAttribute("aria-selected", String(transcriber));
  $("tabProofreading").setAttribute("aria-selected", String(proofreading));
  $("tabAnonymizer").setAttribute("aria-selected", String(anonymizer));
  if (proofreading){
    const recording = SESSION.view.recording;
    attachProofAudio(recording ? recording.audio_token : "", recording ? recording.parts : []);
  } else if (!proofAudio().paused){
    proofAudio().pause();
  }
  if (proofreading || anonymizer) ensureAnonymizerReady();
  return true;
}
