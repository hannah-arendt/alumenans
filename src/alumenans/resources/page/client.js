/* Calls to the application, and the local server's secret. */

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

/* Every error ends up in the program's log, whether or not the screen has a
   place to show it: the window has no console a person could look at. */
export function reportError(where, error, level = "error"){
  const message = `${where}: ${(error && (error.stack || error.message)) || error}`;
  console.error(message);
  localFetch("/page-error", {method:"POST", body:JSON.stringify({level, message})}).catch(() => {});
}

export async function appCall(method, ...args){
  const api = window.pywebview && window.pywebview.api;
  if (!api || typeof api[method] !== "function"){
    throw new Error(tr("error.bridge_not_ready"));
  }
  try {
    const reply = await api[method](...args);
    if (reply && reply.ok === false) reportError(method, reply.error, "warning");
    return reply;
  } catch (error){
    reportError(method, error);
    throw error;
  }
}
