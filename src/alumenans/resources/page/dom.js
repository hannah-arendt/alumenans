/* Small helpers every part of the page uses. */

export const $ = id => document.getElementById(id);
export const esc = s => String(s).replace(/[&<>]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));
export const escAttr = s => esc(s).replace(/"/g, "&quot;");

export function formatBytes(bytes){
  if (!Number.isFinite(bytes)) return "";
  if (bytes < 1024 * 1024) return tr("size.kb", {n: Math.max(1, Math.round(bytes / 1024))});
  if (bytes < 1024 * 1024 * 1024) return tr("size.mb", {n: (bytes / 1024 / 1024).toFixed(1).replace(".0","")});
  return tr("size.gb", {n: (bytes / 1024 / 1024 / 1024).toFixed(1).replace(".0","")});
}

export function formatClock(seconds){
  const value = Math.max(0, Math.floor(Number(seconds) || 0));
  const hours = Math.floor(value / 3600);
  const minutes = Math.floor((value % 3600) / 60);
  const rest = value % 60;
  return hours
    ? `${String(hours).padStart(2,"0")}:${String(minutes).padStart(2,"0")}:${String(rest).padStart(2,"0")}`
    : `${String(minutes).padStart(2,"0")}:${String(rest).padStart(2,"0")}`;
}

export function isTypingTarget(node){
  if (!node) return false;
  const tag = node.tagName;
  return node.isContentEditable || tag === "INPUT" || tag === "TEXTAREA";
}
