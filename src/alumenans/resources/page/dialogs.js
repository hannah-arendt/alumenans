/* The password dialogs. */

import {$} from "./dom.js";

/* We ask for the password in our own window: prompt() in the program's shell may
   be disabled, and in a place like this we'd rather not rely on "may be". */
export function askPassword(){
  return new Promise(resolve => {
    const box = $("keyPassword");
    const first = $("passFirst"), again = $("passAgain"), error = $("passError");
    first.value = again.value = "";
    error.hidden = true;
    const finish = () => {
      box.removeEventListener("close", onClose);
      $("passOk").removeEventListener("click", onOk);
    };
    const onOk = event => {
      if (first.value.length < 4){
        error.textContent = tr("key.password_short");
        error.hidden = false;
        event.preventDefault();
        return;
      }
      if (first.value !== again.value){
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
    $("passOk").addEventListener("click", onOk);
    box.addEventListener("close", onClose);
    box.showModal();
    first.focus();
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
