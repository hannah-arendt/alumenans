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

/* Lets the person change a text where it stands: a field takes its place
   until Enter or a click elsewhere, which give `save` what was typed if it
   differs, or Esc, which leaves it as it was. */
export function editInPlace(holder, value, save){
  const field = document.createElement("input");
  field.className = "in-place";
  field.value = value;
  field.autocomplete = "off";
  field.spellcheck = false;
  holder.textContent = "";
  holder.append(field);
  field.focus();
  field.select();
  let over = false;
  const finish = keep => {
    if (over) return;
    over = true;
    const typed = field.value.trim();
    holder.textContent = value;
    if (keep && typed && typed !== value) save(typed);
  };
  field.addEventListener("keydown", event => {
    if (event.key === "Enter") finish(true);
    else if (event.key === "Escape") finish(false);
    event.stopPropagation();
  });
  field.addEventListener("blur", () => finish(true));
  field.addEventListener("click", event => event.stopPropagation());
}
