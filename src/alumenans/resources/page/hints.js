/* The hint strip: which keys do something where the person is now. What
   of it needs no window.

   `where` describes the place: the tab ("proofreading" or "anonymization");
   whether a menu is open; whether the caret is in the search field; in proofreading, whether the caret is in a turn,
   whether words are selected there, whether there is a recording to play,
   and whether the keyboard is a Mac's, where the keys that delete are
   written otherwise; in anonymization, whether a field of the anonymization
   key is being typed in,
   whether there is an undecided group to go to (`more`), and the selected
   group, if any: whether somebody decided on it, whether it was left
   visible, how many new occurrences it has, and whether a speaker's name is
   in it.

   A key that would do nothing here has no hint.

   Each hint is the key of its text in the catalog, with the number that
   text counts, if it counts one. */
export function hintsFor(where){
  const hint = (say, n) => n === undefined ? {say} : {say, n};
  if (where.menu) return [hint("hint.menu.close")];
  if (where.search) return [hint("hint.search.step"), hint("hint.search.leave")];
  if (where.tab === "proofreading"){
    /* Over selected words Enter, Backspace and Delete are the editor's. */
    if (where.caret && where.selection) return where.audio ? [hint("hint.proof.loop")] : [];
    if (where.caret) return [
      ...(where.audio ? [hint("hint.proof.play_from_caret")] : []),
      hint("hint.proof.split"), hint(where.mac ? "hint.proof.join_mac" : "hint.proof.join")
    ];
    return [
      ...(where.audio ? [hint("hint.proof.play"), hint("hint.proof.click_word"), hint("hint.proof.select_words")] : []),
      hint("hint.proof.flag_menu")
    ];
  }
  if (where.tab !== "anonymization") return [];
  if (where.field) return [hint("hint.anon.save_field"), hint("hint.anon.leave_field")];
  const group = where.group;
  const next = where.more ? [hint("hint.anon.next")] : [];
  if (!group) return [...next, hint("hint.anon.select_words"), hint("hint.anon.chip_menu")];
  /* Enter never changes a decision that was made: on a decided group it
     only takes its new occurrences in. A speaker's name cannot be thrown
     out. */
  const enter = !group.decided ? [hint("hint.anon.mask")]
    : group.fresh ? [hint("hint.anon.take_in", group.fresh)] : [];
  return [
    ...enter,
    ...(group.visible ? [] : [hint("hint.anon.leave_visible")]),
    ...(group.speaker ? [] : [hint("hint.anon.not_pd")]),
    ...next,
    hint("hint.anon.deselect")
  ];
}
