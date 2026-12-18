/* The toast: a line at the bottom of the window that says what has just
   happened, and goes away after a few seconds. */

import {$, esc} from "./dom.js";

const TOAST = {timer:0};

/* With `label`, it has a button called so that does `action`. */
export function toast(message, label, action){
  const box = $("toast");
  box.innerHTML = `<span>${esc(message)}</span>${label ? `<button type="button">${esc(label)}</button>` : ""}`;
  if (label) box.querySelector("button").onclick = () => { hideToast(); void action(); };
  box.hidden = false;
  clearTimeout(TOAST.timer);
  TOAST.timer = setTimeout(hideToast, 6000);
}

export function hideToast(){ $("toast").hidden = true; }
