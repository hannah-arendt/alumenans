"""Operations on an interview: every edit to it, the proofreading check,
the decisions about personal data, and what is saved of it for others."""

import functools
import logging
from collections.abc import Callable

from alumenans.document.editing import EditError
from alumenans.document.transcript import Span
from alumenans.i18n import t
from alumenans.lexicon import study_lexicon
from alumenans.operations.interview_view import export, report
from alumenans.operations.study import named
from alumenans.proofreading import check, shown
from alumenans.session import Open, Refused, operation
from alumenans.storage.interview_store import safe_file_name
from alumenans.study.open_interview import OpenFindings, StaleRevision, Tab, Update
from alumenans.study.study import Worked

log = logging.getLogger(__name__)


def update(run: Callable[..., Update]) -> Callable[..., dict]:
    """Marks a function as an operation on the open interview that returns
    an `Update`. It is `operation(Open)`, and it also makes the reply:

    - The update is described for the frontend (`interview_view.report`).
    - If the function raises StaleRevision, the frontend was showing an
      older interview than the one that is open. The reply has the kind
      "stale" and carries the whole current interview.
    - If the function raises EditError, the request is refused. The
      message of an EditError refers to turns and words by number, so it
      is logged, and the user is shown the general message that the
      error names as its `reason`."""

    @functools.wraps(run)
    def reply(state: Open, *arguments) -> dict:
        language = state.study.language
        try:
            return report(run(state, *arguments), language)
        except StaleRevision:
            return {"ok": False, "kind": "stale", **report(state.interview.whole(), language)}
        except EditError as error:
            log.warning("%s: %s", run.__name__, error)
            raise Refused(t(error.reason)) from None

    return operation(Open)(reply)


@operation(Open)
def interview_view(state: Open):
    """The whole open interview, and the tab it was left on. The window
    asks when it sees an interview open that it does not hold."""

    details = state.interview.details()
    whole = report(state.interview.whole(), state.study.language)
    return {"stage": details.stage, "duration": details.duration, "transcript": whole}


@operation(Open)
def interview_set_stage(state: Open, stage: str):
    """The tab the person is on now: the interview opens there next time,
    and the list of interviews says so."""

    state.interview.set_stage(Tab(stage))
    return {}


# -- editing the transcript ----------------------------------------------------
#
# Each returns an update (see `update` above): the reply says what the
# frontend has to redraw. If the frontend was showing an older interview
# than the one held here, the reply is `stale` and carries the whole
# current one.


@update
def interview_retext(state: Open, revision: int, turn_id: int, text: str) -> Update:
    return state.interview.retext(revision, turn_id, text)


@update
def interview_split(state: Open, revision: int, turn_id: int, before: str, after: str) -> Update:
    return state.interview.split(revision, turn_id, before, after)


@update
def interview_replace(state: Open, revision: int, replacements: list[tuple[Span, str]]) -> Update:
    """Each replacement is a span, as its first and last word, and the
    text to put in its place. All of them are one step."""

    return state.interview.replace(revision, replacements)


@update
def interview_merge(state: Open, revision: int, turn_id: int) -> Update:
    return state.interview.merge(revision, turn_id)


@update
def interview_set_speaker(state: Open, revision: int, turn_id: int, speaker: int) -> Update:
    return state.interview.set_speaker(revision, turn_id, speaker)


@update
def interview_undo(state: Open, tab: str | None = None) -> Update:
    """`tab` is the tab the person is in. If the step to take back was
    made in the other one, nothing changes and the reply says `switch`."""

    return state.interview.undo(tab)


@update
def interview_redo(state: Open, tab: str | None = None) -> Update:
    return state.interview.redo(tab)


@update
def interview_set_topic(state: Open, revision: int, turn_id: int, title: str = "") -> Update:
    """A new topic begins at a turn; the title may be empty."""

    return state.interview.set_topic(revision, turn_id, title)


@update
def interview_remove_topic(state: Open, revision: int, turn_id: int) -> Update:
    return state.interview.remove_topic(revision, turn_id)


# -- proofreading --------------------------------------------------------------


@operation(Open)
def interview_check(state: Open):
    """Runs the proofreading checks on the transcript as it stands. The
    reply names the revision that was checked: the window may have moved
    on while the checks ran."""

    study = state.study
    value = state.interview.value
    remembered = "\n".join(study.vocabulary())
    found = check(value.transcript, study_lexicon(study.language, [remembered]), value.dismissals)
    return {"revision": value.revision, "flags": [shown(flag, value.transcript) for flag in found]}


@update
def interview_dismiss(state: Open, revision: int, spans: list[Span], kind: str) -> Update:
    """The person's "no" to what the program said about each of these
    runs of words: a kind of proofreading flag, or "personal_data"."""

    return state.interview.dismiss(revision, spans, kind)


# -- anonymization: every reply carries what the tab shows ---------------------


@update
def interview_anonymization(state: Open, fresh: bool = False) -> Update:
    """What the anonymization tab shows. Searches the text for personal
    data first if it has changed since the last search, or if `fresh`."""

    return state.interview.anonymization(fresh)


@update
def interview_mask(state: Open, revision: int, group: str, pseudonym: str | None = None) -> Update:
    """Masks a group of the key: under the pseudonym the person typed, or
    with none under the one it had or the one that is worked out."""

    return state.interview.mask(revision, group, pseudonym)


@update
def interview_leave_visible(state: Open, revision: int, group: str) -> Update:
    return state.interview.leave_visible(revision, group)


@update
def interview_take_in(state: Open, revision: int, group: str) -> Update:
    """Fixes the new places a saved group shows in it."""

    return state.interview.take_in(revision, group)


@update
def interview_set_category(state: Open, revision: int, group: str, category: str) -> Update:
    return state.interview.set_category(revision, group, category)


@update
def interview_join_entities(state: Open, revision: int, group: str, into: str) -> Update:
    """Two groups are one; `into` keeps its category and its decision."""

    return state.interview.join(revision, group, into)


@update
def interview_rename(state: Open, revision: int, group: str, name: str = "") -> Update:
    """The person's own name for a group; a blank one gives it back the
    name taken from the text."""

    return state.interview.rename(revision, group, name)


@update
def interview_move_out(state: Open, revision: int, place: str) -> Update:
    """Moves a place out of its group. It is free again: the reply's key
    says where it shows now."""

    return state.interview.move_out(revision, place)


@update
def interview_move_place(state: Open, revision: int, place: str, into: str) -> Update:
    """Puts a place into the group `into`."""

    return state.interview.move_place(revision, place, into)


@update
def interview_mark(state: Open, revision: int, span: Span, category: str) -> Update:
    return state.interview.mark(revision, span, category)


@update
def interview_restore(state: Open, revision: int, spans: list[Span]) -> Update:
    """Takes back the "not personal data" said about these runs of words."""

    return state.interview.restore(revision, spans)


@update
def interview_name_speaker(state: Open, revision: int, speaker: int, name: str = "") -> Update:
    return state.interview.name_speaker(revision, speaker, name)


# -- export: what is saved of the interview for others -------------------------
#
# Each replies with `export`: the name the saved files carry, the words of
# that name that the interview masks (`leaks`), and what was saved, if
# anything (`saved`: when, under what file name, and whether the interview
# is still as it was then).


@operation(Open)
def interview_export(state: Open):
    """What the export tab shows. An interview that has no name for export
    yet gets one the program makes up, and never the name it is worked on
    under: that one may well be the respondent's."""

    interview = state.interview
    if not interview.details().export_name:
        taken = set()
        for entry in state.study.look().entries:
            taken.add(entry.export.name or entry.name if isinstance(entry, Worked) else entry.name)
        number = 1
        while t("export.default_name", n=number) in taken:
            number += 1
        interview.set_export_name(t("export.default_name", n=number))
    return {"export": export(interview)}


@operation(Open)
def interview_set_export_name(state: Open, name: str):
    state.interview.set_export_name(named(name))
    return {"export": export(state.interview)}


@operation(Open)
def interview_save_text(state: Open, *, window):
    """Saves the anonymized interview as plain text, where the person says.
    Refused while a place the search found is undecided."""

    interview = state.interview
    name = interview.details().export_name
    if not name:
        raise Refused(t("export.name_needed"))
    try:
        text, revision = interview.anonymized_text(name)
    except OpenFindings as left:
        raise Refused(t("project.unresolved", count=left.count)) from None
    target = window.ask(
        "save",
        directory=str(state.study.folder),
        save_filename=f"{safe_file_name(name) or 'interview'}-anonymized.txt",
        file_types=(t("api.filetype_text"),),
    )
    if target is None:
        return {"cancelled": True, "export": export(interview)}
    if not target.suffix:
        target = target.with_suffix(".txt")
    try:
        target.write_text(text, encoding="utf-8")
    except OSError as error:
        raise Refused(t("export.save_failed", error=error)) from None
    interview.remember_export(revision, target.name)
    return {"cancelled": False, "export": export(interview)}
