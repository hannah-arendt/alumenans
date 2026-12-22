/* The search field in the bar: what is searched for, and where it is found. */

import {$} from "./dom.js";
import {app} from "./client.js";
import {drawMatches} from "./marks.js";

/* Each match is its turn's index and its start and end in the turn's text.
   `asked` numbers the searches: only the reply to the last one is taken,
   as the query or the transcript may have changed since an earlier one was
   sent. */
export const SEARCH = {query:"", matches:[], asked:0};

/* Searches for what is in the field, in the transcript as the application
   holds it. A search that fails finds nothing: the application logs why. */
export async function search(){
  SEARCH.query = $("searchField").value;
  const asked = ++SEARCH.asked;
  let matches = [];
  if (SEARCH.query.trim()){
    try {
      matches = (await app.interview_find(SEARCH.query)).matches;
    } catch (_error){}
  }
  if (asked !== SEARCH.asked) return;
  SEARCH.matches = matches;
  renderSearch();
  drawMatches();
}

export function renderSearch(){
  $("searchCount").textContent = SEARCH.query.trim()
    ? tr("search.count", {n: 0, total: SEARCH.matches.length}) : "";
}
