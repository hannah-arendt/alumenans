/* The study tab: the study, the list of its interviews, and transcription. */

import {$, editInPlace, esc, escAttr, formatBytes, formatClock} from "./dom.js";
import {app} from "./client.js";
import {renderBar, switchMode} from "./tabs.js";
import {PROOF, takeTranscript} from "./transcript.js";
import {attachProofAudio} from "./player.js";
import {renderProof, resetProofreading, runProofreading} from "./proofreading.js";
import {openAnonymizer} from "./anonymization.js";
import {openExport} from "./export.js";
import {ask, askStudyPassword} from "./dialogs.js";
import {drawJob} from "./job.js";

/* Where the person is in the program: no study, a locked one, an unlocked
   one, a recording chosen, a recording being transcribed, an interview
   open. The application holds that, and tells it as a view (`view.state`
   and what goes with it) with every reply to something that changed it.
   The page keeps the last view it was told and draws from it; it decides
   nothing about the session itself. */
export const SESSION = {
  view:{version:-1, state:"none"},
  /* The unlocked study as the application last told it: its title and the
     list of its interviews. It is null without a study, and for a moment
     after one is unlocked, until the page has asked for it. */
  study:null,
  // The interview file whose transcript the page holds, or is fetching.
  interview:"",
  // Whether the application can be asked yet.
  bridge:false
};

/* What changes without the page asking, as last heard: the running job
   (a download or a transcription). */
export const PROGRESS = {
  // The job's snapshot, or null when no job runs.
  job:null,
  watching:false,
  clock:null
};

/* The states in which a job runs. For each: the element that shows the
   job, and the key of its heading. */
const JOB_PLACE = {
  preparing:["downloadProgress", "media.downloading"],
  transcribing:["transcriptionProgress", "transcribe.running"]
};

/* Takes the session as the application tells it, and draws it. The client
   calls this for every reply that carries a view. */
export function applySession(view){
  const before = SESSION.view;
  SESSION.view = view;
  if (!hasStudy(view)) SESSION.study = null;
  if (hasStudy(view) && !hasStudy(before)) void loadStudyWords();
  /* The list is not part of the view. A change of the state may have
     changed it (a transcription made an interview, say), so the page asks. */
  if (hasStudy(view) && view.state !== before.state) void refreshStudy();
  if (view.state === "open"){
    if (view.interview !== SESSION.interview) void showInterview(view);
  } else if (SESSION.interview){
    /* The application has let go of the interview: the window must too, or
       it would keep showing work it can no longer save. */
    SESSION.interview = "";
    resetProofreading();
    attachProofAudio("");
    switchMode("study");
  }
  if (view.state !== before.state || view.problem) sayProblem(view.problem || "");
  // The clock of a job ticks between the reports of its progress.
  clearInterval(PROGRESS.clock);
  PROGRESS.clock = view.state in JOB_PLACE ? setInterval(renderJob, 1000) : null;
  if (view.state !== before.state) PROGRESS.job = null;
  renderSession();
  watch();
}

/* The states in which a study is unlocked. */
const hasStudy = view => ["unlocked", "chosen", "transcribing", "open"].includes(view.state);

/* Takes the study as the application tells it, and draws it. The client
   calls this for every reply that carries one. */
export function applyStudy(study){
  if (!hasStudy(SESSION.view) || study.folder !== SESSION.view.folder) return;   // the session moved on meanwhile
  SESSION.study = study;
  renderSession();
}

/* Fetches the interview the application has open and shows it on the tab
   it was left on. */
async function showInterview(view){
  SESSION.interview = view.interview;
  try {
    const state = await app.interview_view();
    if (SESSION.view.interview !== view.interview) return;   // the session moved on meanwhile
    resetProofreading();
    PROOF.duration = state.duration;
    PROOF.stage = state.stage;
    PROOF.sameLetters = state.same_letters;
    takeTranscript(state.transcript);
    renderProof();
    if (state.stage === "anonymization") await openAnonymizer();
    else if (state.stage === "export") await openExport();
    else switchMode("proofreading");
    renderSession();
    void runProofreading();
  } catch (error){
    SESSION.interview = "";
    sayProblem(error.message || String(error));
  }
}

/* What went wrong, on the study tab: under the study's head, and on the
   welcome screen, which is all there is to see before a study is open. */
function sayProblem(text){
  $("transcribeError").textContent = $("welcomeError").textContent = text;
}

/* One timer asks the application how far things have come, and only while
   something is under way that ends by itself. */
export function watch(){
  const underWay = ["preparing", "transcribing"].includes(SESSION.view.state);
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
  PROGRESS.job = reply.job;
  renderSession();
}

/* Draws the running job in the place of its state, and hides the place
   of the other. */
function renderJob(){
  for (const [state, [id, heading]] of Object.entries(JOB_PLACE)){
    const running = SESSION.view.state === state;
    $(id).hidden = !running;
    if (running) drawJob($(id), PROGRESS.job, tr(heading), stopJob);
  }
}

/* ---------- the list of interviews ---------- */

const STAGE_NAMES = {proofreading:"tab.proofreading", anonymization:"tab.anonymizer", export:"tab.export"};
const fileName = path => String(path).split(/[\\/]/).pop();
const stem = name => name.replace(/\.[^.]+$/, "");

/* The lines of the list as the application told them, and after them the
   chosen recording if it lies outside the study's folder: the list of the
   folder does not have it. */
function listedInterviews(view){
  const items = SESSION.study.interviews;
  const recording = view.state === "open" ? null : view.recording;
  if (!recording || items.some(item => item.paths[0] === recording.key)) return items;
  return [...items, {
    key:recording.key, name:stem(fileName(recording.key)), project:"", paths:[recording.key],
    size:recording.size, stage:"", exported:false, forgotten_at:null
  }];
}

/* Where an interview stands: what the list says in its second column. */
function standing(item, transcribing){
  if (item.forgotten_at) return tr("stage.forgotten");
  if (transcribing) return tr("stage.transcribing");
  if (!item.project) return tr("study.not_transcribed");
  return tr(item.exported ? "stage.exported" : STAGE_NAMES[item.stage] || "tab.proofreading");
}

function recordingOf(item){
  if (item.forgotten_at) return "";
  if (!item.paths.length) return tr("study.no_audio");
  const files = item.paths.length > 1 ? trn("count.files", item.paths.length) : fileName(item.paths[0]);
  // A recording without work: how much there is to transcribe.
  return item.project ? files : `${files} · ${formatBytes(item.size)}`;
}

/* The list as it was last drawn. It is drawn again only when it differs:
   the panel of the chosen recording stands in it, with a field a person
   may be typing in. */
const LIST = {drawn:"", chosen:""};

function renderStudy(view){
  const study = SESSION.study;
  const transcribing = view.state === "transcribing";
  const recording = view.state === "open" ? null : view.recording;
  const items = listedInterviews(view);
  if (!$("studyTitle").querySelector("input")) $("studyTitle").textContent = study.title;
  const names = new Intl.DisplayNames([UI_LANG], {type:"language"});
  const count = items.filter(item => !item.forgotten_at).length;
  $("studyMeta").textContent = [
    study.folder,
    tr("study.recorded_in", {language: names.of(study.language)}),
    count ? trn("count.interviews", count) : tr("study.no_interviews")
  ].join(" · ");
  $("studyProblems").hidden = !study.problems.length;
  $("studyProblems").innerHTML = study.problems.map(esc).join("<br>");
  $("btnOtherStudy").disabled = $("btnChooseMedia").disabled = transcribing;

  const mine = item => !!recording && item.paths[0] === recording.key;
  const html = `<div class="study-row study-columns">
      <span>${tr("study.column_interview")}</span><span>${tr("study.column_stage")}</span>
      <span>${tr("study.column_recording")}</span><span></span></div>` +
    items.map(item => {
      const on = view.state === "open" ? item.project === view.interview : mine(item);
      const classes = ["study-row", "study-item"];
      if (on) classes.push("on");
      if (item.forgotten_at) classes.push("gone");
      if (transcribing) classes.push("busy");
      return `<div class="${classes.join(" ")}" data-key="${escAttr(item.key)}">
        <span class="row-name">${esc(item.name)}</span>
        <span class="row-stage${item.exported || item.forgotten_at ? " done" : ""}">${esc(standing(item, transcribing && mine(item)))}</span>
        <span class="row-recording">${esc(recordingOf(item))}</span>
        ${item.project
          ? `<button class="row-more quiet" data-more title="${escAttr(tr("study.more"))}"
                     aria-label="${escAttr(tr("study.more"))}" ${transcribing ? "disabled" : ""}>⋯</button>`
          : "<span></span>"}
      </div>`;
    }).join("");
  const list = $("studyList");
  const panel = $("choicePanel");
  if (LIST.drawn !== html){
    LIST.drawn = html;
    document.querySelector(".study-main").append(panel);   // out of the list before it is replaced
    list.innerHTML = html;
  }
  /* The panel of the chosen recording stands under its row: what its
     transcription needs, and then how far it has come. */
  const chosen = recording && items.find(mine);
  const row = chosen && [...list.children].find(node => node.dataset.key === chosen.key);
  panel.hidden = !row;
  if (!row) return;
  if (row.nextSibling !== panel) row.after(panel);
  if (LIST.chosen !== recording.key){
    LIST.chosen = recording.key;
    $("interviewName").value = chosen.name;
  }
  $("choiceForm").hidden = transcribing;
  $("choiceFiles").textContent = recording.parts
    .map(part => part.duration ? `${part.name} (${formatClock(part.duration)})` : part.name).join(" · ");
  $("btnTranscribe").disabled = !SESSION.bridge;
}

/* Draws the study tab from the session and the progress last heard:
   without a study the ways into one, with a study its interviews. Until
   the list of an unlocked study has arrived, the welcome screen stays: if
   the list cannot be read, the screen says why, and the user can choose
   another folder there. */
export function renderSession(){
  const view = SESSION.view;
  $("studyWelcome").hidden = !!SESSION.study;
  $("studyHome").hidden = !SESSION.study;
  if (SESSION.study){
    renderStudy(view);
  } else {
    /* The first time a language is used its models are downloaded, and
       that takes a while: the window shows the download meanwhile, in
       place of the ways into a study. */
    const preparing = view.state === "preparing";
    $("studyWelcomeNote").hidden = $("studyWelcomeWays").hidden = preparing;
    $("btnStudyFolder").disabled = !SESSION.bridge;
    $("choicePanel").hidden = true;
    LIST.drawn = LIST.chosen = "";
    $("studyList").innerHTML = "";
    renderLastStudy();
  }
  renderJob();
  renderBar();
}

/* What the buttons of the tab ask for. Each asks the application and leaves
   the rest to the view that comes back; what goes wrong is said by the tab. */
async function asking(what){
  sayProblem("");
  try {
    return await what();
  } catch (error){
    sayProblem(error.message || String(error));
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

/* Asks for the study as it is on disk now: when the state changes, and
   when the list comes into view. The client applies the reply. */
export async function refreshStudy(){
  if (!hasStudy(SESSION.view)) return;
  const first = !SESSION.study;
  try {
    await app.study_view();
    // An earlier attempt to read the list may have left its error on the welcome screen.
    if (first) sayProblem("");
  } catch (error){
    sayProblem(error.message || String(error));
  }
}

const itemOf = key => SESSION.study ? listedInterviews(SESSION.view).find(item => item.key === key) : null;

/* A click on a line of the list: its work opens if there is any, and
   otherwise its recording is chosen. What is left of a deleted interview
   opens nothing. */
export function openInterview(key){
  const item = itemOf(key);
  if (!item || item.forgotten_at || SESSION.view.state === "transcribing") return;
  if (item.project && item.project === SESSION.view.interview){
    // It is the open one: back to where it was left.
    if (PROOF.stage === "anonymization") void openAnonymizer();
    else if (PROOF.stage === "export") void openExport();
    else switchMode("proofreading");
    return;
  }
  void asking(() => app.open_interview(key));
}

/* A recording that is not in the study's folder, through the file picker. */
export function chooseRecording(){
  return asking(() => app.choose_recording());
}

/* One more file of the chosen recording, for an interview that was interrupted. */
export function addPart(){
  return asking(() => app.add_part());
}

export function startTranscription(){
  return asking(async () => {
    await app.transcribe(Number($("speakerCount").value), $("interviewName").value.trim());
    await hear();
  });
}

/* Stops the running job, a download or a transcription. */
export function stopJob(){
  return asking(async () => {
    await app.stop_job();
    await hear();
  });
}

export function renameStudy(){
  editInPlace($("studyTitle"), SESSION.study.title, title => void asking(() => app.study_rename(title)));
}

/* ---------- the menu of an interview's line ---------- */

export function hideRowMenu(){ $("rowMenu").hidden = true; }

export function openRowMenu(button){
  const row = button.closest("[data-key]");
  const item = itemOf(row.dataset.key);
  if (!item) return;
  const actions = {
    rename:() => editInPlace(row.querySelector(".row-name"), item.name,
      name => void asking(() => app.rename_interview(item.key, name))),
    again:() => transcribeAgain(item),
    find:() => findRecording(item),
    delete:() => deleteInterview(item.key)
  };
  const menu = $("rowMenu");
  menu.innerHTML = `<button type="button" data-do="rename">${tr("study.rename")}</button>` +
    (item.paths.length ? `<button type="button" data-do="again">${tr("transcribe.again")}…</button>`
      : item.project ? `<button type="button" data-do="find">${tr("study.find_recording")}</button>` : "") +
    `<button type="button" data-do="delete">${tr("study.delete")}</button>`;
  menu.hidden = false;
  const box = button.getBoundingClientRect();
  menu.style.left = Math.max(8, Math.min(box.right - menu.offsetWidth, window.innerWidth - menu.offsetWidth - 8)) + "px";
  menu.style.top = Math.min(box.bottom + 4, window.innerHeight - menu.offsetHeight - 8) + "px";
  menu.onclick = event => {
    const picked = event.target.closest("[data-do]");
    if (!picked) return;
    hideRowMenu();
    void actions[picked.dataset.do]();
  };
}

/* An interview whose recording was moved or renamed is told where it is.
   The application asks for the file; when it is not as long as the
   recording that was transcribed, the person is asked before it is taken. */
function findRecording(item){
  return asking(async () => {
    const found = await app.find_recording(item.key);
    if (!found.files) return;
    const agreed = await ask(
      tr("find.title", {name: item.name}),
      `<p>${tr("find.differs", {now: formatClock(found.now), was: formatClock(found.was)})}</p>
       <p><small>${found.files.map(path => esc(fileName(path))).join("<br>")}</small></p>`,
      tr("find.attach"));
    if (agreed) await app.attach_recording(item.key, found.files);
  });
}

/* Transcribing again replaces the work: the question says so, and asks
   how many speakers to listen for this time. */
async function transcribeAgain(item){
  const counts = Array.from({length:10}, (_, index) => index + 1)
    .map(n => `<option value="${n}"${n === 2 ? " selected" : ""}>${esc(trn("speakers.people", n))}</option>`).join("");
  const agreed = await ask(
    tr("transcribe.again_title", {name: item.name}),
    `<p>${tr("transcribe.again_warning")}</p>
     <label>${tr("speakers.question")} <select id="againSpeakers">${counts}</select></label>`,
    tr("transcribe.again"));
  if (!agreed) return;
  return asking(async () => {
    await app.transcribe_again(item.key, Number($("againSpeakers").value));
    await hear();
  });
}

/* Deletes an interview of the list, after a question that names what goes
   and what was not saved of it. "Forget the original" on the export tab
   is this too. */
export async function deleteInterview(key){
  // What the list says of the interview may be older than its last change.
  await refreshStudy();
  const item = itemOf(key);
  if (!item || !item.project) return;
  const lost = !item.exported_at ? tr("delete.nothing_saved")
    : `${item.exported ? "" : tr("delete.saved_older") + " "}${tr("delete.no_key")}`;
  const agreed = await ask(
    tr("delete.title", {name: item.name}),
    `<p>${tr("delete.what", {file: esc(fileName(item.project))})}</p>
     ${item.paths.length ? `<label class="ask-check"><input type="checkbox" id="deleteRecording">
       <span>${trn("delete.recording", item.paths.length, {size: formatBytes(item.size)})}<br>
       <small>${item.paths.map(path => esc(fileName(path))).join("<br>")}</small></span></label>` : ""}
     <p>${tr("delete.for_good")}</p>
     <p class="ask-lost">${lost}</p>`,
    tr("common.delete"));
  if (!agreed) return;
  const box = $("deleteRecording");
  return asking(() => app.delete_interview(item.key, !!(box && box.checked)));
}

/* The study opened last time: one click and its password, instead of
   hunting for the folder again on every launch. */
export const LAST_STUDY = {folder:"", name:""};

function renderLastStudy(){
  const button = $("btnLastStudy");
  button.hidden = !LAST_STUDY.folder || hasStudy(SESSION.view) || SESSION.view.state === "preparing";
  button.textContent = tr("study.reopen_last", {name: LAST_STUDY.name});
  button.title = LAST_STUDY.folder;
}

export async function loadLastStudy(){
  try {
    const reply = await app.last_study_folder();
    LAST_STUDY.folder = reply.folder || "";
    LAST_STUDY.name = reply.name || "";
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
