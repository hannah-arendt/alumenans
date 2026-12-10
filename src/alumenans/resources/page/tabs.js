/* Switching between the three tabs. */

import {$} from "./dom.js";
import {ACTIVE_TRANSCRIPTION, TRANSCRIBER} from "./session.js";
import {PROOF} from "./transcript.js";
import {attachProofAudio, proofAudio} from "./player.js";
import {ensureAnonymizerReady} from "./anonymization.js";

export function switchMode(mode){
  if (mode !== "transcriber" && ACTIVE_TRANSCRIPTION.has(TRANSCRIBER.status.status)){
    $("transcribeError").textContent = tr("transcribe.wait_or_stop");
    return false;
  }
  if (mode === "proofreading" && !PROOF.turns.length && !TRANSCRIBER.result) return false;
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
    attachProofAudio(
      TRANSCRIBER.media ? TRANSCRIBER.media.audio_token : "",
      TRANSCRIBER.media ? TRANSCRIBER.media.parts : []
    );
  } else if (!proofAudio().paused){
    proofAudio().pause();
  }
  if (proofreading || anonymizer) ensureAnonymizerReady();
  return true;
}
