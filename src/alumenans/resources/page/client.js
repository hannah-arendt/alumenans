/* Calls to the application, and the local server's secret. */

import {applySession, applyStudy} from "./session.js";

/* The program's local server answers only this window: the secret of this
   launch comes in the window's address and goes with every request. Without
   it any program on the machine, or a web page, could ask for the open
   interview's recording. */
export const SESSION = new URLSearchParams(location.search).get("session") || "";

function localFetch(path, options = {}){
  const headers = new Headers(options.headers || {});
  headers.set("X-ALumenans-Session", SESSION);
  return fetch(path, {...options, headers});
}

/* Sends an error to the program's log. The window has no console that a
   person could look at, so the page reports two kinds of error this way:
   - an uncaught JavaScript exception (see main.js);
   - a call to the application that pywebview failed to deliver.
   The report is sent over HTTP, not as an operation, because the operations
   may be the thing that is broken. Replies from an operation are not
   reported, even refusals and failures: Python logs its own failures. */
export function reportError(where, error){
  const message = `${where}: ${(error && (error.stack || error.message)) || error}`;
  console.error(message);
  localFetch("/page-error", {method:"POST", body:JSON.stringify({message})}).catch(() => {});
}

/* What the application answers when it does not do what was asked. `kind`
   says which way: "refused" (it cannot be done, and the message says why to
   the person), "stale" (the window showed an older interview; `reply` is the
   current one), "wrong_password", "failed" (nobody expected it). */
export class AppError extends Error {
  constructor(reply){
    super(reply.error || "");
    this.kind = reply.kind;
    this.reply = reply;
  }
}

async function call(operation, args){
  const api = window.pywebview && window.pywebview.api;
  if (!api || typeof api[operation] !== "function"){
    throw new Error(tr("error.bridge_not_ready"));
  }
  let reply;
  try {
    reply = await api[operation](...args);
  } catch (error){
    reportError(operation, error);
    throw error;
  }
  /* Where the person is now, when the operation changed it or the page had
     not heard: the session is drawn from it before the caller goes on. */
  if (reply.session) applySession(reply.session);
  // The study's title and list, when the operation looked at them.
  if (reply.study) applyStudy(reply.study);
  if (reply.ok) return reply;
  throw new AppError(reply);
}

/* The application's operations: `await app.study_words()` asks for one and
   gives its reply, or throws an AppError. The names and their arguments are
   those of the functions marked as operations in the application; a test
   reads every `app.<name>(` in the page against them. */
export const app = new Proxy({}, {
  get: (_target, operation) => (...args) => call(operation, args)
});
