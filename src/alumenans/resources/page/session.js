/* The first tab: the study, its interviews, and transcription. */

import {$, esc, escAttr, formatBytes, formatClock} from "./dom.js";
import {appCall} from "./client.js";
import {switchMode} from "./tabs.js";
import {PROOF, takeTranscript} from "./transcript.js";
import {attachProofAudio} from "./player.js";
import {renderProof, resetProofreading, runProofreading} from "./proofreading.js";
import {SETUP} from "./anonymization.js";
import {askStudyPassword} from "./dialogs.js";

export const TRANSCRIBER = {
  bridgeReady:false,
  media:null,
  status:{status:"idle"},
  result:null,
  pollTimer:null,
  clockTimer:null,
  maxProgress:0,
  projectStarted:false
};

export const ACTIVE_TRANSCRIPTION = new Set(["running", "cancelling"]);
const TRANSCRIPTION_STAGES = ["audio", "listening", "assembling"];
/* Recognition and voice separation are computed at the same time, so in
   the interface they are one step: showing two lit up at once would lie
   about the order of work. */
const STAGE_ALIAS = {speakers:"listening", speech:"listening"};
const STAGE_RANGE = {
  starting:[0, .02],
  audio:[.02, .10],
  listening:[.10, 1],
  speakers:[.10, .42],
  speech:[.42, 1],
  assembling:[1, 1],
  done:[1, 1]
};

/* The finished transcript goes only into the project file in the study folder.
   Status polling renders the result many times, so the project is created once. */
function startProjectOnce(result){
  if (TRANSCRIBER.projectStarted || !result || !result.text) return;
  TRANSCRIBER.projectStarted = true;
  PROJECT.candidate = null;
  renderResumePrompt();
  PROJECT.creating = createProject();
}

function overallTranscriptionProgress(status){
  let candidate;
  if (status.status === "done"){
    candidate = 1;
  } else if (Number.isFinite(status.overall_fraction)){
    candidate = Math.max(0, Math.min(1, status.overall_fraction));
  } else {
    const range = STAGE_RANGE[status.stage] || STAGE_RANGE.starting;
    const local = Number.isFinite(status.fraction)
      ? Math.max(0, Math.min(1, status.fraction))
      : 0;
    candidate = range[0] + (range[1] - range[0]) * local;
  }
  TRANSCRIBER.maxProgress = Math.max(TRANSCRIBER.maxProgress, candidate);
  return TRANSCRIBER.maxProgress;
}

function renderTranscriptionStages(status){
  const stage = STAGE_ALIAS[status.stage] || status.stage;
  const current = TRANSCRIPTION_STAGES.indexOf(stage);
  document.querySelectorAll(".transcription-stage").forEach((element, index) => {
    element.classList.toggle("done", status.status === "done" || (current >= 0 && index < current));
    element.classList.toggle(
      "active",
      ACTIVE_TRANSCRIPTION.has(status.status) && index === current
    );
  });
}

function updateTranscriptionClock(){
  const started = Number(TRANSCRIBER.status.started_at);
  $("transcriptionElapsed").textContent = started
    ? formatClock(Date.now() / 1000 - started)
    : "00:00";
}

export function renderTranscriber(){
  const status = TRANSCRIBER.status || {status:"idle"};
  const active = ACTIVE_TRANSCRIPTION.has(status.status);
  const media = TRANSCRIBER.media;
  const result = TRANSCRIBER.result || status.result;

  $("mediaEmpty").hidden = !!media;
  $("mediaSelected").hidden = !media;
  if (media){
    $("mediaName").textContent = media.name;
    $("mediaMeta").textContent = [
      media.extension,
      formatBytes(media.size),
      Number.isFinite(media.duration) ? formatClock(media.duration) : ""
    ].filter(Boolean).join(" · ");
  }

  /* A recording is chosen into an open study: its work is saved, encrypted,
     only there. */
  $("btnChooseMedia").disabled = !TRANSCRIBER.bridgeReady || active || !STUDY.unlocked;
  if (!media){
    const hint = STUDY.unlocked ? "media.formats" : "media.study_first";
    $("mediaEmpty").dataset.i18n = hint;
    $("mediaEmpty").textContent = tr(hint);
  }
  $("btnTranscribe").disabled = !TRANSCRIBER.bridgeReady || !media || active;
  $("speakerCount").disabled = active;
  $("tabProofreading").disabled = active || (!result && !PROOF.turns.length);
  $("tabAnonymizer").disabled = active;

  const showProgress = ["running", "cancelling", "cancelled", "error"].includes(status.status);
  $("transcriptionProgress").hidden = !showProgress;
  $("transcriptionResult").hidden = status.status !== "done" || !result;
  $("btnCancelTranscription").disabled = !active || status.status === "cancelling";

  if (showProgress){
    const titles = {
      running:tr("transcribe.running"),
      cancelling:tr("transcribe.cancelling"),
      cancelled:tr("transcribe.cancelled"),
      error:tr("transcribe.failed")
    };
    $("transcriptionHeading").textContent = titles[status.status] || tr("tab.transcriber");
    $("transcriptionMessage").textContent = status.error || status.message || "";
    const overall = overallTranscriptionProgress(status);
    $("transcriptionFill").style.width = `${Math.round(overall * 100)}%`;
    $("transcriptionFill").parentElement.setAttribute("aria-valuenow", String(Math.round(overall * 100)));
    renderTranscriptionStages(status);
    updateTranscriptionClock();
  }

  const showListen = status.status === "running" && !!media;
  $("listenPrompt").hidden = !showListen;

  if (status.status === "done" && result){
    TRANSCRIBER.result = result;
    startProjectOnce(result);
    const speakers = new Set((result.turns || []).map(turn => turn.speaker)).size;
    $("resultName").textContent = result.source_name || (media && media.name) || tr("result.default_name");
    $("resultMeta").textContent =
      `${formatClock(result.duration)} · ${tr("result.speakers", {n: speakers})} · ${tr("result.turns", {n: (result.turns || []).length})}`;
    $("transcriptOutput").textContent = result.text || "";
  }
}

export function stopTranscriptionTimers(){
  clearTimeout(TRANSCRIBER.pollTimer);
  clearInterval(TRANSCRIBER.clockTimer);
  TRANSCRIBER.pollTimer = null;
  TRANSCRIBER.clockTimer = null;
}

export async function pollTranscription(){
  try {
    TRANSCRIBER.status = await appCall("get_transcription_status");
    if (TRANSCRIBER.status.result) TRANSCRIBER.result = TRANSCRIBER.status.result;
    renderTranscriber();
    if (ACTIVE_TRANSCRIPTION.has(TRANSCRIBER.status.status)){
      TRANSCRIBER.pollTimer = setTimeout(pollTranscription, 600);
      if (!TRANSCRIBER.clockTimer){
        TRANSCRIBER.clockTimer = setInterval(updateTranscriptionClock, 1000);
      }
    } else {
      stopTranscriptionTimers();
    }
  } catch (error) {
    stopTranscriptionTimers();
    $("transcribeError").textContent = error.message || String(error);
  }
}

export async function chooseMedia(){
  $("transcribeError").textContent = "";
  try {
    const selected = await appCall("choose_media");
    if (!selected.ok) throw new Error(selected.error || tr("error.open_file"));
    if (selected.cancelled) return;
    TRANSCRIBER.media = selected;
    TRANSCRIBER.result = null;
    TRANSCRIBER.status = {status:"idle"};
    TRANSCRIBER.maxProgress = 0;
    TRANSCRIBER.projectStarted = false;
    PROJECT.ready = false;
    PROJECT.state = null;
    PROJECT.creating = null;
    PROJECT.path = selected.project || "";
    PROJECT.error = "";
    resetProofreading();
    attachProofAudio(selected.audio_token || "", selected.parts || []);
    renderTranscriber();
    await lookForSavedProject();
  } catch (error) {
    $("transcribeError").textContent = error.message || String(error);
  }
}

export async function startTranscription(){
  $("transcribeError").textContent = "";
  try {
    const speakerCount = Number($("speakerCount").value);
    const started = await appCall("start_transcription", speakerCount);
    if (!started.ok) throw new Error(started.error || tr("error.start_transcription"));
    resetProofreading();
    TRANSCRIBER.result = null;
    TRANSCRIBER.maxProgress = 0;
    TRANSCRIBER.projectStarted = false;
    TRANSCRIBER.status = {
      status:"running", stage:"starting", message:tr("transcribe.starting"),
      fraction:0, overall_fraction:0, started_at:Date.now() / 1000
    };
    renderTranscriber();
    stopTranscriptionTimers();
    pollTranscription();
  } catch (error) {
    $("transcribeError").textContent = error.message || String(error);
  }
}

export async function resetTranscription(){
  try { await appCall("reset_transcription"); } catch (error) {}
  stopTranscriptionTimers();
  TRANSCRIBER.media = null;
  TRANSCRIBER.result = null;
  TRANSCRIBER.status = {status:"idle"};
  TRANSCRIBER.maxProgress = 0;
  TRANSCRIBER.projectStarted = false;
  PROJECT.ready = false;
  PROJECT.state = null;
  PROJECT.creating = null;
  PROJECT.path = "";
  PROJECT.candidate = null;
  renderResumePrompt();
  attachProofAudio("");
  resetProofreading();
  $("interviewGuide").value = "";
  $("interviewNotes").value = "";
  $("transcribeError").textContent = "";
  renderTranscriber();
}

/* The work on an interview lives in its file, which the application keeps:
   the window asks for it and shows it. */
export const PROJECT = {
  ready:false,
  path:"",
  state:null,
  creating:null,
  error:"",
  candidate:null
};

async function createProject(){
  try {
    const saved = await appCall(
      "interview_create",
      $("interviewGuide").value.trim(),
      $("interviewNotes").value.trim()
    );
    PROJECT.ready = !!saved.ok;
    PROJECT.state = saved.state || null;
    PROJECT.path = saved.path || "";
    PROJECT.error = saved.ok ? "" : (saved.error || "");
  } catch (error){
    PROJECT.ready = false;
    PROJECT.state = null;
    PROJECT.error = error.message || String(error);
  }
}

/* The guide and notes the person wrote for this interview are saved as
   soon as the window notices they changed. */
export function saveContext(){
  if (PROJECT.ready) void appCall("interview_save_context", PROOF.guide, PROOF.notes);
}

export function renderResumePrompt(){
  const state = PROJECT.candidate;
  $("resumeSection").hidden = !state;
  if (!state) return;
  $("resumeMeta").textContent = trn("count.turns", state.transcript.order.length);
}

async function lookForSavedProject(){
  PROJECT.candidate = null;
  renderResumePrompt();
  try {
    const found = await appCall("interview_load");
    if (found.ok && found.state){
      PROJECT.candidate = found.state;
      PROJECT.path = found.path || "";
      showSavedContext(found.state);
    }
  } catch (error){
    PROJECT.candidate = null;
  }
  renderResumePrompt();
}

/* The guide and notes saved with an interview go into their fields as soon
   as the interview is found. Where nothing was saved, the field keeps what
   the study's documents put there. */
function showSavedContext(state){
  if (state.guide) $("interviewGuide").value = state.guide;
  if (state.notes) $("interviewNotes").value = state.notes;
}

export function resumeSavedProject(){
  const state = PROJECT.candidate;
  if (!state) return;
  resetProofreading();
  PROOF.sourceName = state.recording || (TRANSCRIBER.media && TRANSCRIBER.media.name) || "";
  PROOF.duration = state.duration;
  PROOF.guide = state.guide;
  PROOF.notes = state.notes;
  takeTranscript(state.transcript);
  showSavedContext(state);
  PROJECT.ready = true;
  PROJECT.state = state;
  PROJECT.candidate = null;
  renderResumePrompt();
  TRANSCRIBER.result = {
    source_name:PROOF.sourceName,
    duration:PROOF.duration,
    turns:PROOF.turns,
    text:""
  };
  switchMode("proofreading");
  renderProof();
  renderTranscriber();
  void runProofreading();
}

/* Twenty interviews are one piece of work, not twenty different ones. What they
   usually share is the guide, the programme and the "do not anonymise" list; the program
   learns about this from the folder that the person picks once.
   By team convention the file name already contains the series code, the
   interviewer's initials, the number and the pseudonym, so there is no need to ask
   for all that separately — reading it is enough. */
export const STUDY = {folder:"", title:"", recordings:[], problems:[], chosen:"", documents:[], team:false, unlocked:false};

/* What the program knows about an interview by looking at its project file.
   A recording in the folder is only the start of the work, not the work itself: an
   interview whose audio file has already been deleted stays in the list and opens. */
function describeRecording(recording){
  const parts = [];
  if (recording.interviewer) parts.push(recording.interviewer);
  if (!recording.project) parts.push(tr("study.not_transcribed"));
  else {
    parts.push(trn("count.turns", recording.turns));
    if (recording.anonymized) parts.push(tr("study.anonymized"));
    else if (recording.edited) parts.push(tr("study.edited", {n: recording.edited}));
  }
  if (!recording.audio) parts.push(tr("study.no_audio"));
  else if (recording.parts > 1) parts.push(trn("count.recordings", recording.parts));
  return parts.join(" · ");
}

export function renderStudy(){
  $("studyTitle").textContent = STUDY.title
    ? tr("study.titled", {title: STUDY.title})
    : (STUDY.folder ? tr("study.untitled") : tr("study.none"));
  const recordingCount = STUDY.recordings.length;
  $("studyMeta").textContent = STUDY.folder
    ? [STUDY.folder, recordingCount ? trn("count.interviews", recordingCount) : tr("study.no_interviews")]
        .filter(Boolean).join(" · ")
    : tr("study.choose_hint");

  $("studyProblems").hidden = !STUDY.problems.length;
  $("studyProblems").innerHTML = STUDY.problems.map(esc).join("<br>");

  $("studyList").hidden = !recordingCount;
  $("studyList").innerHTML = STUDY.recordings.map((recording, index) => `
    <button class="study-item ${recording.name === STUDY.chosen ? "on" : ""}"
            data-recording="${index}">
      ${esc(recording.label)}
      <small>${esc(describeRecording(recording))}</small>
    </button>`).join("");
}

/* Notes belong to a specific conversation and are filled in once it has been
   chosen — not before: someone else's notes in the field are worse than an empty field. */
async function loadNotesFor(fileName){
  if (!fileName) return;
  try {
    const reply = await appCall("study_documents", fileName.replace(/\.[^.]+$/, ""));
    const own = (reply.documents || []).filter(doc => doc.text);
    if (own.length && !$("interviewNotes").value.trim()){
      $("interviewNotes").value = own.map(doc => doc.text).join("\n\n");
    }
  } catch (error){ /* there may be no notes — that's fine */ }
}

/* The study opened last time: one click and its password, instead of
   hunting for the folder again on every launch. */
export const LAST_STUDY = {folder:""};

function renderLastStudy(){
  const button = $("btnLastStudy");
  button.hidden = !LAST_STUDY.folder || STUDY.unlocked;
  button.title = LAST_STUDY.folder;
}

export async function loadLastStudy(){
  try {
    const reply = await appCall("last_study_folder");
    LAST_STUDY.folder = (reply && reply.ok && reply.folder) || "";
  } catch (_error) {
    LAST_STUDY.folder = "";
  }
  renderLastStudy();
}

/* folder: a known study folder; empty asks for one in the folder picker. */
export async function openStudyFolder(folder = ""){
  try {
    const chosen = await appCall("study_open", folder);
    if (!chosen.ok) throw new Error(chosen.error || tr("error.open_folder"));
    if (chosen.cancelled) return;
    /* The program has let go of the previous study and its recording: the
       window must too, or it would keep showing work it can no longer save. */
    STUDY.unlocked = false;
    /* The detectors are those of a study's language: loaded anew for this one. */
    SETUP.requested = false;
    SETUP.stage = "idle";
    STUDY.folder = chosen.folder;
    STUDY.title = "";
    STUDY.recordings = [];
    STUDY.problems = [];
    STUDY.documents = [];
    await resetTranscription();
    renderStudy();
    renderLastStudy();
    /* Every file of the study is encrypted with one password: set when the
       study is started, asked once per session to open it. */
    const mode = chosen.exists ? "unlock" : "new";
    /* A new study is asked which language its interviews are recorded in,
       named in the language of the interface. The one the interface is in
       is offered first. */
    const names = new Intl.DisplayNames([UI_LANG], {type:"language"});
    const named = code => names.of(code).replace(/^./u, first => first.toLocaleUpperCase(UI_LANG));
    $("studyLanguage").replaceChildren(...chosen.languages.map(code => new Option(named(code), code)));
    if (chosen.languages.includes(UI_LANG)) $("studyLanguage").value = UI_LANG;
    let found = null;
    let complaint = "";
    while (!found){
      const password = await askStudyPassword(mode, complaint);
      if (!password) return;
      /* The first time a language is used its models are downloaded, and
         that takes a while: the window says what is being fetched. */
      const watching = setInterval(async () => {
        const state = await appCall("models_state").catch(() => null);
        if (state && state.message) $("studyMeta").textContent = state.message;
      }, 800);
      const reply = await (mode === "new"
        ? appCall("study_create", password, $("studyLanguage").value)
        : appCall("study_unlock", password)
      ).finally(() => clearInterval(watching));
      if (reply.ok){
        found = reply;
      } else if (reply.wrong_password){
        complaint = reply.error || tr("study.password_wrong");
      } else {
        throw new Error(reply.error || tr("error.open_folder"));
      }
    }
    STUDY.unlocked = true;
    LAST_STUDY.folder = found.folder;
    renderLastStudy();
    STUDY.folder = found.folder;
    STUDY.title = found.title || "";
    STUDY.recordings = found.recordings || [];
    STUDY.problems = found.problems || [];
    STUDY.documents = found.documents || [];
    // The guide and programme belong to the series: fill them in right away.
    if (found.guide) $("interviewGuide").value = found.guide;
    renderStudy();
    renderStudyVersion(found.version);
    renderTranscriber();
    void loadStudyWords();
  } catch (error){
    $("transcribeError").textContent = error.message || String(error);
  }
}

export async function useRecording(index){
  const recording = STUDY.recordings[index];
  if (!recording) return;
  $("transcribeError").textContent = "";
  try {
    if (!recording.audio){
      /* The audio file is gone but the work exists — open it without the audio. */
      if (!recording.project) throw new Error(tr("study.nothing_for_interview"));
      const opened = await appCall("interview_open", recording.project);
      if (!opened.ok) throw new Error(opened.error || tr("error.open_work"));
      STUDY.chosen = recording.name;
    void loadNotesFor(recording.name);
      void loadNotesFor(recording.name);
      TRANSCRIBER.media = null;
      PROJECT.path = opened.path || "";
      PROJECT.candidate = opened.state || null;
      attachProofAudio("");
      renderStudy();
      renderTranscriber();
      renderResumePrompt();
      if (PROJECT.candidate) resumeSavedProject();
      return;
    }
    const selected = await appCall("choose_media", recording.paths[0], recording.paths);
    if (!selected.ok) throw new Error(selected.error || tr("error.open_recording"));
    STUDY.chosen = recording.name;
    TRANSCRIBER.media = selected;
    TRANSCRIBER.result = null;
    TRANSCRIBER.status = {status:"idle"};
    TRANSCRIBER.maxProgress = 0;
    TRANSCRIBER.projectStarted = false;
    PROJECT.ready = false;
    PROJECT.state = null;
    PROJECT.creating = null;
    resetProofreading();
    attachProofAudio(selected.audio_token || "", selected.parts || []);
    renderStudy();
    renderTranscriber();
    await lookForSavedProject();
  } catch (error){
    $("transcribeError").textContent = error.message || String(error);
  }
}

export const STUDY_WORDS = {list:[]};

export function renderStudyWords(){
  $("proofStudyWords").hidden = !STUDY_WORDS.list.length;
  $("studyWordsList").innerHTML = STUDY_WORDS.list.map(word => `
    <span class="study-word" data-word="${escAttr(word)}">${esc(word)}
      <button type="button" title="${escAttr(tr("words.remove"))}">×</button></span>`).join("");
  $("studyWordsList").querySelectorAll(".study-word button").forEach(button => {
    button.onclick = async () => {
      const reply = await appCall(
        "study_remove_word", button.parentElement.dataset.word);
      if (reply.ok){ STUDY_WORDS.list = reply.words || []; renderStudyWords(); }
    };
  });
}

async function loadStudyWords(){
  try {
    const reply = await appCall("study_words");
    STUDY_WORDS.list = reply.words || [];
  } catch (error){ STUDY_WORDS.list = []; }
  renderStudyWords();
}

/* The version of the study file is always in view. The common trouble with such folders
   is that someone works from last year's guide and nobody knows. */
function renderStudyVersion(studyVersion){
  const section = $("studyVersion");
  const hasTeam = !!(studyVersion && studyVersion.version);
  section.hidden = !hasTeam;
  /* The teamwork buttons are shown only to those who started the work
     from a study file from the lead. Whoever just needs a transcript of their own
     interview doesn't need to know they exist. */
  STUDY.team = hasTeam;
  $("btnSendToTeam").hidden = !hasTeam;
  if (!hasTeam) return;
  const parts = [tr("study.version", {version: studyVersion.version})];
  if (studyVersion.issued_at) parts.push(studyVersion.issued_at);
  if (studyVersion.issued_by) parts.push(studyVersion.issued_by);
  section.textContent = parts.join(" · ");
}
