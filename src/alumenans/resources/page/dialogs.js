/* The dialogs: a question to the person, and the study's password. */

import {$} from "./dom.js";

/* Asks the person before something that cannot be taken back: a title,
   what is to happen (markup, which may hold fields for the caller to read
   afterwards), and what the button that agrees says. True if they agree. */
export function ask(title, body, agree){
  return new Promise(resolve => {
    const box = $("askDialog");
    $("askTitle").textContent = title;
    $("askBody").innerHTML = body;
    $("askOk").textContent = agree;
    // Esc closes a dialog without saying how: what the last one said must not stay.
    box.returnValue = "";
    box.addEventListener("close", () => resolve(box.returnValue === "ok"), {once:true});
    box.showModal();
  });
}

/* The study password: set once when a study is started, typed once per
   session to open it. mode is "new" or "unlock"; the reply is "" on cancel. */
const STUDY_PASSWORD_MIN = 8;

export function askStudyPassword(mode, errorText){
  return new Promise(resolve => {
    const creating = mode === "new";
    const box = $("studyPassword");
    const first = $("studyPassFirst"), again = $("studyPassAgain"), error = $("studyPassError");
    $("studyPassTitle").textContent = tr(creating ? "study.password_title_new" : "study.password_title_unlock");
    $("studyPassNote").textContent = tr(creating ? "study.password_note_new" : "study.password_note_unlock");
    $("studyPassOk").textContent = tr(creating ? "study.password_create" : "study.password_open");
    $("studyPassAgainRow").hidden = $("studyLanguageRow").hidden = !creating;
    first.autocomplete = creating ? "new-password" : "current-password";
    first.value = again.value = "";
    error.textContent = errorText || "";
    error.hidden = !errorText;
    const finish = () => {
      box.removeEventListener("close", onClose);
      $("studyPassOk").removeEventListener("click", onOk);
    };
    const onOk = event => {
      if (!first.value){
        event.preventDefault();
        return;
      }
      if (creating && first.value.length < STUDY_PASSWORD_MIN){
        error.textContent = tr("study.password_short", {n: STUDY_PASSWORD_MIN});
        error.hidden = false;
        event.preventDefault();
        return;
      }
      if (creating && first.value !== again.value){
        error.textContent = tr("key.password_mismatch");
        error.hidden = false;
        event.preventDefault();
      }
    };
    const onClose = () => {
      const value = box.returnValue === "ok" ? first.value : "";
      first.value = again.value = "";
      finish();
      resolve(value);
    };
    $("studyPassOk").addEventListener("click", onOk);
    box.addEventListener("close", onClose);
    box.showModal();
    first.focus();
  });
}
