"""Operations on the open interview: the edits to its text, the proofreading
check, the decisions about personal data, and the export."""

import functools
import logging
from collections.abc import Callable

from alumenans.document.editing import EditError
from alumenans.document.interview import Hint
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
    """Returns the whole open interview, with the tab that it was left on,
    the duration of its recording, and the letters that its language
    compares as one."""

    details = state.interview.details()
    whole = report(state.interview.whole(), state.study.language)
    return {
        "stage": details.stage,
        "duration": details.duration,
        "same_letters": state.study.language.same_letters,
        "transcript": whole,
    }


@operation(Open)
def interview_set_stage(state: Open, stage: str):
    """Stores the tab that the user is on. The interview opens on that tab
    next time, and the study's list of interviews shows it."""

    state.interview.set_stage(Tab(stage))
    return {}


# -- editing the text ----------------------------------------------------------
#
# The operations from here to the export return an `Update` (see `update`
# above). Each is documented at the method of `OpenInterview` that it calls.


@update
def interview_retext(state: Open, revision: int, turn_id: int, text: str) -> Update:
    return state.interview.retext(revision, turn_id, text)


@update
def interview_split(state: Open, revision: int, turn_id: int, before: str, after: str) -> Update:
    return state.interview.split(revision, turn_id, before, after)


@update
def interview_replace(state: Open, revision: int, replacements: list[tuple[Span, str]]) -> Update:
    """Replaces the words of each span with new text, as one step. A
    replacement is a span, given as its first and its last word, and the
    text to put in its place."""

    return state.interview.replace(revision, replacements)


@update
def interview_merge(state: Open, revision: int, turn_id: int) -> Update:
    return state.interview.merge(revision, turn_id)


@update
def interview_set_speaker(state: Open, revision: int, turn_id: int, speaker: int) -> Update:
    return state.interview.set_speaker(revision, turn_id, speaker)


@update
def interview_undo(state: Open) -> Update:
    return state.interview.undo()


@update
def interview_redo(state: Open) -> Update:
    return state.interview.redo()


@update
def interview_set_topic(state: Open, revision: int, turn_id: int, title: str = "") -> Update:
    """Marks a turn as the beginning of a topic. The title may be empty."""

    return state.interview.set_topic(revision, turn_id, title)


@update
def interview_remove_topic(state: Open, revision: int, turn_id: int) -> Update:
    return state.interview.remove_topic(revision, turn_id)


# -- proofreading --------------------------------------------------------------


@operation(Open)
def interview_check(state: Open):
    """Runs the proofreading checks on the current text, and returns the
    flags. The reply names the revision that was checked, because the
    interview may change while the checks run."""

    study = state.study
    value = state.interview.value
    remembered = "\n".join(study.vocabulary())
    found = check(value.transcript, study_lexicon(study.language, [remembered]), value.dismissals)
    return {"revision": value.revision, "flags": [shown(flag, value.transcript) for flag in found]}


@update
def interview_dismiss(state: Open, revision: int, spans: list[Span], kind: str) -> Update:
    """Records that the user disagrees with a hint about each span. `kind`
    is the kind of hint: "proofreading" for a proofreading flag, or
    "personal_data" for a finding of the search."""

    return state.interview.dismiss(revision, spans, Hint(kind))


# -- anonymization -------------------------------------------------------------


@update
def interview_anonymization(state: Open, fresh: bool = False) -> Update:
    """Searches the text for personal data, and returns the groups. The
    search is skipped if the text has not changed since the last search,
    unless `fresh` is true."""

    return state.interview.anonymization(fresh)


@update
def interview_mask(state: Open, revision: int, group: str, pseudonym: str | None = None) -> Update:
    """Masks a group. If `pseudonym` is given, the group is masked under
    it. Otherwise the group keeps the pseudonym that it had, or gets the
    one that is worked out for it."""

    return state.interview.mask(revision, group, pseudonym)


@update
def interview_leave_visible(state: Open, revision: int, group: str) -> Update:
    return state.interview.leave_visible(revision, group)


@update
def interview_take_in(state: Open, revision: int, group: str) -> Update:
    """Fixes every free place of a group in the group's entity."""

    return state.interview.take_in(revision, group)


@update
def interview_set_category(state: Open, revision: int, group: str, category: str) -> Update:
    return state.interview.set_category(revision, group, category)


@update
def interview_join_entities(state: Open, revision: int, group: str, into: str) -> Update:
    """Merges the group `group` into the group `into`, which keeps its
    category and its decision."""

    return state.interview.join(revision, group, into)


@update
def interview_rename(state: Open, revision: int, group: str, name: str = "") -> Update:
    """Gives a group a name that the user chose. An empty name gives the
    group back the name that is taken from the text."""

    return state.interview.rename(revision, group, name)


@update
def interview_move_out(state: Open, revision: int, place: str) -> Update:
    """Moves a place out of its group. The place is free again, and the
    groups in the reply show which group it is in now."""

    return state.interview.move_out(revision, place)


@update
def interview_move_place(state: Open, revision: int, place: str, into: str) -> Update:
    """Moves a place into the group `into`."""

    return state.interview.move_place(revision, place, into)


@update
def interview_mark(state: Open, revision: int, span: Span, category: str) -> Update:
    return state.interview.mark(revision, span, category)


@update
def interview_restore(state: Open, revision: int, spans: list[Span]) -> Update:
    """Takes back the user's "this is not personal data" for each span."""

    return state.interview.restore(revision, spans)


@update
def interview_name_speaker(state: Open, revision: int, speaker: int, name: str = "") -> Update:
    return state.interview.name_speaker(revision, speaker, name)


# -- export --------------------------------------------------------------------
#
# Each of these operations replies with `export`, which
# `interview_view.export` describes.


@operation(Open)
def interview_export(state: Open):
    """Returns the export of the interview. If the interview has no name
    for export yet, it gets a generated one, such as "Interview 3". The
    name that the interview is worked on under is never used for export,
    because it may be the respondent's name."""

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
    """Changes the name that the exported files of the interview carry."""

    state.interview.set_export_name(named(name))
    return {"export": export(state.interview)}


@operation(Open)
def interview_save_text(state: Open, *, window):
    """Saves the anonymized interview as plain text, in a file that the
    user chooses in a dialog. Refuses while the user has not decided about
    every place that the search found."""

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
