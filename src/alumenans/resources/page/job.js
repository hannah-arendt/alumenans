/* The progress of a job, such as a download or a transcription: a heading,
   what the job says it is doing, a bar, the time since the job started, and
   a button that stops it. It looks the same wherever it is shown. */

import {formatClock} from "./dom.js";

/* Draws a job into the element `box`.

   `job` is the job's snapshot as the `progress` operation reports it:
   `message`, `fraction` (from 0 to 1, or null while it is not known) and
   `started_at` (seconds since the epoch). It is null before the first
   report. `stop` is called when the user presses the stop button. */
export function drawJob(box, job, heading, stop){
  if (!box.firstElementChild){
    box.innerHTML = `<div class="progress-head">
        <div class="progress-copy">
          <h2 class="job-heading"></h2>
          <p class="progress-message"></p>
        </div>
        <div class="elapsed"></div>
        <button class="job-stop"></button>
      </div>
      <div class="progress-track" role="progressbar" aria-valuemin="0" aria-valuemax="100">
        <div class="progress-fill"></div>
      </div>`;
  }
  const part = name => box.querySelector("." + name);
  // The texts are set on every draw: the interface language can change
  // while a job runs.
  part("job-stop").textContent = tr("job.stop");
  part("job-stop").onclick = stop;
  part("job-heading").textContent = heading;
  part("progress-message").textContent = job?.message || "";
  part("elapsed").textContent = formatClock(elapsed(job, Date.now() / 1000));
  const percent = shownPercent(job);
  part("progress-fill").style.width = `${percent ?? 0}%`;
  if (percent === null) part("progress-track").removeAttribute("aria-valuenow");
  else part("progress-track").setAttribute("aria-valuenow", String(percent));
}

/* How many seconds the job has run at the time `now`. */
export function elapsed(job, now){
  const started = Number(job?.started_at);
  return started ? Math.max(0, now - started) : 0;
}

/* The filled part of the bar in percent, or null if the job has not said
   how far it is. */
export function shownPercent(job){
  const fraction = job?.fraction;
  if (typeof fraction !== "number" || !Number.isFinite(fraction)) return null;
  return Math.round(Math.max(0, Math.min(1, fraction)) * 100);
}
