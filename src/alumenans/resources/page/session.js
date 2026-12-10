/* The first tab: the study, its interviews, and transcription. */

import {$, esc, escAttr, formatBytes, formatClock} from "./dom.js";
import {app} from "./client.js";
import {switchMode} from "./tabs.js";
import {PROOF, takeTranscript} from "./transcript.js";
import {attachProofAudio} from "./player.js";
import {renderProof, resetProofreading, runProofreading} from "./proofreading.js";
import {renderSetup, searchPersonalData} from "./anonymization.js";
import {askStudyPassword} from "./dialogs.js";

/* Where the person is in the program: no study, a locked one, an unlocked
   one, a recording chosen, a recording being transcribed, an interview
   open. The application holds that, and tells it as a view (`view.state`
   and what goes with it) with every reply to something that changed it.
   The page keeps the last view it was told and draws from it; it decides
   nothing about the session itself. */
export const SESSION = {
  view:{version:-1, state:"none"},
  // The interview file whose transcript the page holds, or is fetching.
  interview:"",
  // Whether the application can be asked yet.
  bridge:false
};

/* What changes without the page asking, as last heard: the transcription,
   the download of a language's models, the loading of the detectors. */
export const PROGRESS = {
  transcription:{status:"idle"},
  download:"",
  detectors:{stage:"idle", error:null},
  watching:false,
  clock:null,
  shown:0
};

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

/* Takes the session as the application tells it, and draws it. The client
   calls this for every reply that carries a view. */
export function applySession(view){
  const before = SESSION.view;
  SESSION.view = view;
  const name = current => current.recording ? current.recording.name : "";
  if (view.study && !before.study){
    // The guide belongs to the series: fill it in right away.
    if (view.study.guide) $("interviewGuide").value = view.study.guide;
    void loadStudyWords();
  }
  if (view.state === "open"){
    if (view.interview !== SESSION.interview) void showInterview(view);
  } else {
    if (SESSION.interview){
      /* The application has let go of the interview: the window must too, or
         it would keep showing work it can no longer save. */
      SESSION.interview = "";
      resetProofreading();
      attachProofAudio("");
      switchMode("transcriber");
    }
    if (view.state === "chosen" && name(view) !== name(before)){
      $("interviewNotes").value = "";
      void loadNotesFor(name(view));
    }
  }
  if (view.state !== before.state || view.problem) $("transcribeError").textContent = view.problem || "";
  clearInterval(PROGRESS.clock);
  PROGRESS.clock = view.state === "transcribing" ? setInterval(updateTranscriptionClock, 1000) : null;
  if (view.state !== "transcribing") PROGRESS.shown = 0;
  renderSession();
  watch();
}

/* Fetches the interview the application has open and shows it for proofreading. */
async function showInterview(view){
  SESSION.interview = view.interview;
  try {
    const state = await app.interview_view();
    if (SESSION.view.interview !== view.interview) return;   // the session moved on meanwhile
    resetProofreading();
    PROOF.sourceName = state.recording || (view.recording && view.recording.name) || "";
    PROOF.duration = state.duration;
    PROOF.guide = state.guide;
    PROOF.notes = state.notes;
    takeTranscript(state.transcript);
    /* The guide and notes saved with an interview go into their fields.
       Where no guide was saved, the field keeps the study's. */
    if (state.guide) $("interviewGuide").value = state.guide;
    $("interviewNotes").value = state.notes || "";
    switchMode("proofreading");
    renderProof();
    renderSession();
    void runProofreading();
  } catch (error){
    SESSION.interview = "";
    $("transcribeError").textContent = error.message || String(error);
  }
}

/* One timer asks the application how far things have come, and only while
   something is under way that ends by itself. */
export function watch(){
  const underWay = ["preparing", "transcribing"].includes(SESSION.view.state)
    || PROGRESS.detectors.stage === "models";
  if (PROGRESS.watching || !underWay) return;
  PROGRESS.watching = true;
  setTimeout(async () => {
    await hear();
    PROGRESS.watching = false;
    watch();
  }, 600);
}

/* Asks once. If the session has moved since the page last heard, the reply
   carries its view, and the client applies it. */
export async function hear(){
  let reply;
  try {
    reply = await app.progress(SESSION.view.version);
  } catch (error){
    return;
  }
  const loading = PROGRESS.detectors.stage;
  PROGRESS.transcription = reply.transcription;
  PROGRESS.download = reply.download;
  PROGRESS.detectors = reply.detectors;
  renderSession();
  renderSetup();
  // The detectors have arrived: the text can be searched now.
  const settled = ["done", "failed"].includes(PROGRESS.detectors.stage);
  if (loading !== PROGRESS.detectors.stage && settled && !$("anonymizerView").hidden) void searchPersonalData();
}

function overallTranscriptionProgress(status){
  let candidate;
  if (Number.isFinite(status.overall_fraction)){
    candidate = Math.max(0, Math.min(1, status.overall_fraction));
  } else {
    const range = STAGE_RANGE[status.stage] || STAGE_RANGE.starting;
    const local = Number.isFinite(status.fraction)
      ? Math.max(0, Math.min(1, status.fraction))
      : 0;
    candidate = range[0] + (range[1] - range[0]) * local;
  }
  PROGRESS.shown = Math.max(PROGRESS.shown, candidate);
  return PROGRESS.shown;
}

function renderTranscriptionStages(status){
  const stage = STAGE_ALIAS[status.stage] || status.stage;
  const current = TRANSCRIPTION_STAGES.indexOf(stage);
  document.querySelectorAll(".transcription-stage").forEach((element, index) => {
    element.classList.toggle("done", current >= 0 && index < current);
    element.classList.toggle("active", index === current);
  });
}

function updateTranscriptionClock(){
  const started = Number(PROGRESS.transcription.started_at);
  $("transcriptionElapsed").textContent = started
    ? formatClock(Date.now() / 1000 - started)
    : "00:00";
}

/* What the program knows about an interview by looking at its file.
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

/* Draws the first tab from the session and the progress last heard. */
export function renderSession(){
  const view = SESSION.view;
  const study = view.study;
  const recording = view.recording;
  const transcribing = view.state === "transcribing";
  const status = PROGRESS.transcription;

  /* Twenty interviews are one piece of work, not twenty different ones: the
     program learns what they share from the folder the person picks once. */
  $("studyTitle").textContent = study && study.title
    ? tr("study.titled", {title: study.title})
    : (view.folder ? tr("study.untitled") : tr("study.none"));
  const interviews = study ? study.recordings : [];
  if (view.state === "preparing"){
    /* The first time a language is used its models are downloaded, and
       that takes a while: the window says what is being fetched. */
    $("studyMeta").textContent = PROGRESS.download || tr("study.preparing");
  } else if (view.folder){
    $("studyMeta").textContent = [
      view.folder,
      study ? (interviews.length ? trn("count.interviews", interviews.length) : tr("study.no_interviews")) : ""
    ].filter(Boolean).join(" · ");
  } else {
    $("studyMeta").textContent = tr("study.choose_hint");
  }
  const problems = study ? study.problems : [];
  $("studyProblems").hidden = !problems.length;
  $("studyProblems").innerHTML = problems.map(esc).join("<br>");
  $("studyList").hidden = !interviews.length;
  $("studyList").innerHTML = interviews.map((item, index) => {
    const on = (recording && item.name === recording.name) || (view.interview && item.project === view.interview);
    return `
    <button class="study-item ${on ? "on" : ""}" data-recording="${index}" ${transcribing ? "disabled" : ""}>
      ${esc(item.label)}
      <small>${esc(describeRecording(item))}</small>
    </button>`;
  }).join("");
  renderStudyVersion(study && study.version);
  renderLastStudy();
  $("btnStudyFolder").disabled = !SESSION.bridge || transcribing;

  $("mediaEmpty").hidden = !!recording;
  $("mediaSelected").hidden = !recording;
  if (recording){
    $("mediaName").textContent = recording.name;
    $("mediaMeta").textContent = [
      recording.extension,
      formatBytes(recording.size),
      Number.isFinite(recording.duration) ? formatClock(recording.duration) : ""
    ].filter(Boolean).join(" · ");
  } else {
    /* A recording is chosen into an open study: its work is saved, encrypted,
       only there. */
    const hint = study ? "media.formats" : "media.study_first";
    $("mediaEmpty").dataset.i18n = hint;
    $("mediaEmpty").textContent = tr(hint);
  }
  $("btnChooseMedia").disabled = !SESSION.bridge || !study || transcribing;
  /* A recording whose interview is open can be transcribed again, which
     replaces the work: the button says so, and asks first. */
  const again = view.state === "open" ? "transcribe.again" : "transcribe.start";
  $("btnTranscribe").dataset.i18n = again;
  $("btnTranscribe").textContent = tr(again);
  $("btnTranscribe").disabled = !SESSION.bridge || !recording || transcribing;
  $("speakerCount").disabled = transcribing;
  $("tabProofreading").disabled = view.state !== "open";
  $("tabAnonymizer").disabled = view.state !== "open";

  $("transcriptionProgress").hidden = !transcribing;
  $("listenPrompt").hidden = !transcribing;
  $("btnCancelTranscription").disabled = !transcribing || status.status === "cancelling";
  if (transcribing){
    $("transcriptionHeading").textContent =
      tr(status.status === "cancelling" ? "transcribe.cancelling" : "transcribe.running");
    $("transcriptionMessage").textContent = status.message || "";
    const overall = overallTranscriptionProgress(status);
    $("transcriptionFill").style.width = `${Math.round(overall * 100)}%`;
    $("transcriptionFill").parentElement.setAttribute("aria-valuenow", String(Math.round(overall * 100)));
    renderTranscriptionStages(status);
    updateTranscriptionClock();
  }
}

/* What the buttons of the tab ask for. Each asks the application and leaves
   the rest to the view that comes back; what goes wrong is said by the tab. */
async function asking(what){
  $("transcribeError").textContent = "";
  try {
    return await what();
  } catch (error){
    $("transcribeError").textContent = error.message || String(error);
    return null;
  }
}

/* folder: a known study folder; empty asks for one in the folder picker.
   Every file of the study is encrypted with one password: set when the
   study is started, asked once per session to open it. */
export function openStudyFolder(folder = ""){
  return asking(async () => {
    const chosen = await app.study_open(folder);
    if (chosen.cancelled) return;
    let complaint = "";
    while (SESSION.view.state === "locked"){
      const view = SESSION.view;
      const mode = view.exists ? "unlock" : "new";
      /* A new study is asked which language its interviews are recorded in,
         named in the language of the interface. The one the interface is in
         is offered first. */
      const names = new Intl.DisplayNames([UI_LANG], {type:"language"});
      const named = code => names.of(code).replace(/^./u, first => first.toLocaleUpperCase(UI_LANG));
      $("studyLanguage").replaceChildren(...view.languages.map(code => new Option(named(code), code)));
      if (view.languages.includes(UI_LANG)) $("studyLanguage").value = UI_LANG;
      const password = await askStudyPassword(mode, complaint);
      if (!password) return;
      try {
        await (mode === "new"
          ? app.study_create(password, $("studyLanguage").value)
          : app.study_unlock(password));
      } catch (error){
        // A wrong password is asked for again; anything else ends the attempt.
        if (error.kind !== "wrong_password") throw error;
        complaint = error.message || tr("study.password_wrong");
      }
    }
  });
}

/* An interview of the study, by its place in the list: its work opens if
   there is any, and otherwise its recording is chosen. */
export function openInterview(index){
  const item = SESSION.view.study && SESSION.view.study.recordings[index];
  if (item) void asking(() => app.open_interview(item.key));
}

/* A recording that is not in the study's folder, through the file picker. */
export function chooseRecording(){
  return asking(() => app.choose_recording());
}

export function startTranscription(){
  return asking(async () => {
    const asked = [
      Number($("speakerCount").value), $("interviewGuide").value.trim(), $("interviewNotes").value.trim()
    ];
    if (SESSION.view.state !== "open"){
      await app.transcribe(...asked);
    } else if (confirm(tr("transcribe.again_warning"))){
      await app.transcribe_again(...asked);
    }
    await hear();
  });
}

export function cancelTranscription(){
  return asking(async () => {
    await app.cancel_transcription();
    await hear();
  });
}

/* The guide and notes the person wrote for this interview are saved as
   soon as the window notices they changed. */
export function saveContext(){
  if (SESSION.view.state === "open") void app.interview_save_context(PROOF.guide, PROOF.notes).catch(() => {});
}

/* Notes belong to a specific conversation and are filled in once it has been
   chosen — not before: someone else's notes in the field are worse than an empty field. */
async function loadNotesFor(fileName){
  if (!fileName) return;
  try {
    const reply = await app.study_documents(fileName.replace(/\.[^.]+$/, ""));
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
  button.hidden = !LAST_STUDY.folder || !!SESSION.view.study || SESSION.view.state === "preparing";
  button.title = LAST_STUDY.folder;
}

export async function loadLastStudy(){
  try {
    const reply = await app.last_study_folder();
    LAST_STUDY.folder = reply.folder || "";
  } catch (_error) {
    LAST_STUDY.folder = "";
  }
  renderLastStudy();
}

/* The words the study remembers. */
export const STUDY_WORDS = {list:[]};

export function renderStudyWords(){
  $("proofStudyWords").hidden = !STUDY_WORDS.list.length;
  $("studyWordsList").innerHTML = STUDY_WORDS.list.map(word => `
    <span class="study-word" data-word="${escAttr(word)}">${esc(word)}
      <button type="button" title="${escAttr(tr("words.remove"))}">×</button></span>`).join("");
  $("studyWordsList").querySelectorAll(".study-word button").forEach(button => {
    button.onclick = async () => {
      const reply = await app.study_remove_word(button.parentElement.dataset.word).catch(() => null);
      if (reply){ STUDY_WORDS.list = reply.words || []; renderStudyWords(); }
    };
  });
}

async function loadStudyWords(){
  try {
    const reply = await app.study_words();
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
  $("btnSendToTeam").hidden = !hasTeam;
  if (!hasTeam) return;
  const parts = [tr("study.version", {version: studyVersion.version})];
  if (studyVersion.issued_at) parts.push(studyVersion.issued_at);
  if (studyVersion.issued_by) parts.push(studyVersion.issued_by);
  section.textContent = parts.join(" · ");
}
