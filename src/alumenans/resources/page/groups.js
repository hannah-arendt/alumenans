/* The anonymization key: what of it needs no window.

   The application sends the groups in the order of the text. A group has
   occurrences: runs of words, or a speaker's name. An occurrence is fixed
   when the person put it in the group, and free otherwise; a group nobody
   saved has no decision and only free occurrences. */

/* The categories of the anonymization key, in its order. A place may have a kind. */
export const CATEGORIES = [
  {key:"person", name:"cat.person"},
  {key:"org", name:"cat.org"},
  {key:"place", name:"cat.place", kinds:[
    {key:"place:country", name:"hand.country"},
    {key:"place:region", name:"hand.region"},
    {key:"place:city", name:"hand.city"},
    {key:"place:district", name:"hand.district"},
    {key:"place:address", name:"hand.address"}
  ]},
  {key:"contact", name:"cat.contact"},
  {key:"age", name:"cat.age"},
  {key:"birth", name:"cat.birth"},
  {key:"other", name:"cat.other"}
];

/* Every category and kind, a kind after its category. */
export const ALL_CATEGORIES = CATEGORIES.flatMap(
  category => [category, ...(category.kinds || []).map(kind => ({...kind, kind:true}))]
);

/* The category without its kind; what the anonymization key does not know is "other". */
export function baseCategory(category){
  const base = String(category || "").split(":")[0];
  return CATEGORIES.some(known => known.key === base) ? base : "other";
}

/* The category as the anonymization key files it: a kind it does not know is
   a plain category. */
export function filedUnder(category){
  return ALL_CATEGORIES.some(known => known.key === category) ? category : baseCategory(category);
}

export const hasFree = group => group.occurrences.some(occurrence => !occurrence.fixed);
export const hasSpeaker = group => group.occurrences.some(occurrence => occurrence.speaker != null);

/* How an occurrence looks, on a chip and in the anonymization key: "free" while
   nobody decided on it, else its group's decision, "masked" or "visible". */
export const lookOf = (group, occurrence) => occurrence.fixed ? group.decision : "free";

/* How a group's row looks: its decision, or "free" for one nobody saved. */
export const lookOfGroup = group => group.decision || "free";

/* Whether a group stands after a point of the text. */
const after = (group, at) => group.at[0] > at[0] || (group.at[0] === at[0] && group.at[1] > at[1]);

/* The next group, in the order of the text, that has an occurrence nobody
   decided on: the first after `at` (a turn and a word in it), else the
   first of all. Null if there is none. */
export function nextUndecided(groups, at){
  const open = groups.filter(hasFree);
  return (at && open.find(group => after(group, at))) || open[0] || null;
}

/* What Enter does to a group: it masks one nobody saved, takes the new
   occurrences of a saved one in, and changes nothing else. */
export function enterCommand(group){
  if (!group.decision) return "mask";
  return hasFree(group) ? "take_in" : null;
}

/* Which occurrence each word is part of: word id -> {group, occurrence}.
   Where a free occurrence lies over a fixed one, the words of the fixed one
   stay its. */
export function occurrencesByWord(groups, wordsOf){
  const found = new Map();
  for (const fixed of [false, true]){
    for (const group of groups){
      for (const occurrence of group.occurrences){
        if (!occurrence.span || occurrence.fixed !== fixed) continue;
        const entry = {group, occurrence};
        for (const word of wordsOf(occurrence.span)) found.set(word, entry);
      }
    }
  }
  return found;
}

/* What a drop means. `dragged` is what the person holds: a group, by its
   key and category, or one `occurrence` of it; `speaker` says whether a
   speaker's name is in what is held. `target` is what it is over:
   "group:<key>", "category:<key>", "dismissed", or nothing. Null where
   nothing can be dropped.

   A group goes onto a category (it changes category), onto another group
   (the two are one) or onto "not personal data". One occurrence goes onto
   another group or onto "not personal data". A speaker's name cannot be
   thrown out. */
export function dropCommand(dragged, target){
  const [kind, ...rest] = String(target || "").split(":");
  const what = rest.join(":");
  if (kind === "dismissed") return dragged.speaker ? null : {command:"dismiss"};
  if (kind === "group"){
    return what === dragged.group ? null : {command:dragged.occurrence ? "move" : "merge", into:what};
  }
  if (kind === "category" && !dragged.occurrence && what !== filedUnder(dragged.category)){
    return {command:"category", category:what};
  }
  return null;
}

/* Another masked group that has this pseudonym already. A pseudonym in
   brackets is shared on purpose. */
export function samePseudonym(groups, group){
  if (group.decision !== "masked" || group.pseudonym.startsWith("[")) return null;
  return groups.find(other => other.key !== group.key
    && other.decision === "masked" && other.pseudonym === group.pseudonym) || null;
}

/* What a typed pseudonym asks for: "visible" when a masked group's field
   was emptied, "mask" when it says something new, null when nothing is to
   be done. A field left as it was asks for nothing, whatever the group
   shows: selecting saves nothing. */
export function typedCommand(group, value){
  const typed = value.trim();
  if (!typed) return group.decision === "masked" ? "visible" : null;
  if (group.decision === "masked" && typed === group.pseudonym) return null;
  return "mask";
}
