"""The open interview: each action edits, saves and returns an update. The
tests read an update as the frontend is told it."""

import random
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from alumenans import languages
from alumenans.document.editing import EditError
from alumenans.document.interview import Hint, Interview, validate
from alumenans.document.speech_table import SpeechTable
from alumenans.document.transcript import from_machine_turns
from alumenans.anonymization.findings import detect
from alumenans.operations.interview_view import export, report
from alumenans.study.open_interview import OpenFindings, OpenInterview, StaleRevision, Update
from alumenans.storage.cipher import StudySecret
from alumenans.storage.interview_store import Details, InterviewStore

from tests.test_detection_findings import without_models


def machine_turn(speaker, text, start, step=1.0):
    return {
        "speaker": speaker,
        "words": [
            {"text": word, "start": start + step * index, "end": start + step * index + 0.8}
            for index, word in enumerate(text.split())
        ],
    }


class Told:
    """An open interview together with what the frontend is told of it:
    a method that returns an update returns the reply made of it."""

    def __init__(self, interview):
        self._interview = interview

    def __getattr__(self, name):
        attribute = getattr(self._interview, name)
        if not callable(attribute):
            return attribute

        def told(*arguments, **named):
            result = attribute(*arguments, **named)
            return report(result, languages.get("ru")) if isinstance(result, Update) else result

        return told

    def view(self):
        return self.whole()

    def export(self):
        return export(self._interview)


class OpenInterviewTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.store = None

    def tearDown(self):
        if self.store is not None:
            self.store.close()
        self.temporary.cleanup()

    def open(self, *turns):
        """An interview of three turns (words 1-3, 4-7, 8-10) unless given."""

        turns = turns or (
            machine_turn(1, "Привет, как дела?", 0.0),
            machine_turn(2, "Хорошо. А у тебя?", 10.0),
            machine_turn(1, "Тоже неплохо, спасибо.", 20.0),
        )
        machine = from_machine_turns(turns)
        details = Details(30.0, "ru", "recording")
        if self.store is None:
            path = Path(self.temporary.name, "recording.interview.alumenans")
            self.store = InterviewStore.create(path, StudySecret(b"s" * 16, b"k" * 32), machine, details)
        else:
            self.store.restart(machine, details)
        # The search runs with the detectors that need no model.
        language = without_models(languages.get("ru"))
        self.interview = Told(OpenInterview(self.store, Interview(transcript=machine), language))
        return self.interview

    def texts(self):
        return [(turn.speaker, turn.text) for turn in self.interview.value.transcript.turns]

    def assert_saved(self):
        validate(self.interview.value)
        self.assertEqual(self.store.load(), self.interview.value)

    # -- other wordings ------------------------------------------------------

    def test_the_other_wordings_of_a_word_come_from_the_table_of_the_speech_model(self):
        turn = machine_turn(1, "a word", 0.0)
        for word in turn["words"]:
            word["confidence"] = 0.9
        self.open(turn)
        # The table of two seconds. At the second word, which begins after
        # one second, the model was unsure between two pieces.
        rows = np.full((50, 3), -20.0, dtype=np.float32)
        rows[:, 0] = 0.0
        rows[25] = np.log([0.1, 0.6, 0.3])
        table = SpeechTable.of([rows], model="m", pieces=("<blk>", " word", " ward"), blank=0, frame_seconds=0.04)
        self.store.restart(self.interview.value.transcript, Details(2.0, "ru", "recording"), table)
        first, second = self.interview.value.transcript.turns[0].words

        with patch.object(self.store, "speech_table", wraps=self.store.speech_table) as read:
            (other,) = self.interview.other_wordings(second)
            self.assertEqual((other.text, other.share, other.spelled), ("ward", 0.5, "ward"))
            self.assertEqual(self.interview.other_wordings(first), ())
            # They are computed once.
            self.assertIs(self.interview.other_wordings(second)[0], other)
        # The table is read from the file once.
        self.assertEqual(read.call_count, 1)

        # A word that the user retyped has none.
        self.interview.retext(0, 1, "a sword")
        retyped = self.interview.value.transcript.turns[0].words[1]
        self.assertEqual((retyped.text, self.interview.other_wordings(retyped)), ("sword", ()))

    def test_a_word_typed_beside_a_word_does_not_change_its_other_wordings(self):
        turn = machine_turn(1, "a word", 0.0, step=0.8)
        for word in turn["words"]:
            word["confidence"] = 0.9
        self.open(turn)
        # The model was unsure in the last frames of the second word.
        rows = np.full((40, 3), -20.0, dtype=np.float32)
        rows[:, 0] = 0.0
        rows[38] = np.log([0.1, 0.6, 0.3])
        table = SpeechTable.of([rows], model="m", pieces=("<blk>", " word", " ward"), blank=0, frame_seconds=0.04)
        self.store.restart(self.interview.value.transcript, Details(1.6, "ru", "recording"), table)

        # The new word takes the end of the second word's time.
        self.interview.retext(0, 1, "a word here")
        second = self.interview.value.transcript.turns[0].words[1]
        self.assertEqual((second.text, second.confidence), ("word", 0.9))
        self.assertLess(second.end, 38 * 0.04)
        self.assertEqual([other.text for other in self.interview.other_wordings(second)], ["ward"])

    def test_an_interview_without_a_table_has_no_other_wordings(self):
        self.open()
        word = self.interview.value.transcript.turns[0].words[0]
        self.assertEqual(self.interview.other_wordings(word), ())

    # -- reports -------------------------------------------------------------

    def test_the_view_is_the_whole_transcript(self):
        view = self.open().view()
        self.assertEqual(view["revision"], 0)
        self.assertEqual(view["order"], [1, 2, 3])
        self.assertEqual([turn["id"] for turn in view["changed"]], [1, 2, 3])
        self.assertEqual(
            view["changed"][0],
            {
                "id": 1,
                "speaker": 1,
                "start": 0.0,
                "end": 2.8,
                "words": [
                    {"id": 1, "text": "Привет,", "start": 0.0, "end": 0.8},
                    {"id": 2, "text": "как", "start": 1.0, "end": 1.8},
                    {"id": 3, "text": "дела?", "start": 2.0, "end": 2.8},
                ],
            },
        )
        self.assertFalse(view["undo"] or view["redo"])

    def test_typing_reports_the_one_turn_and_is_saved(self):
        change = self.open().retext(0, 2, "Хорошо. А у вас?")
        self.assertEqual(change["revision"], 1)
        self.assertEqual(change["order"], [1, 2, 3])
        self.assertEqual([turn["id"] for turn in change["changed"]], [2])
        self.assertEqual(change["changed"][0]["words"][3]["text"], "вас?")
        self.assertTrue(change["undo"])
        self.assert_saved()

    def test_deleting_a_turns_text_takes_it_out_of_the_order(self):
        change = self.open().retext(0, 2, "")
        self.assertEqual(change["order"], [1, 3])
        self.assertEqual(change["changed"], [])
        self.assert_saved()

    # -- refusals --------------------------------------------------------------

    def test_an_edit_to_an_old_revision_is_refused(self):
        interview = self.open()
        interview.retext(0, 2, "Хорошо.")
        before = interview.value.transcript
        with self.assertRaises(StaleRevision):
            interview.retext(0, 2, "Плохо.")
        self.assertIs(interview.value.transcript, before)
        self.assert_saved()

    def test_an_edit_that_does_not_fit_changes_nothing(self):
        interview = self.open()
        for action in (
            lambda: interview.retext(0, 99, "Да."),
            lambda: interview.split(0, 1, "", "Привет, как дела?"),  # at the start of a turn
            lambda: interview.split(0, 1, "Привет, как дела?", " "),  # at its end
            lambda: interview.merge(0, 1),  # no turn before the first
        ):
            with self.assertRaises(EditError):
                action()
        self.assertEqual(interview.value.revision, 0)
        self.assertFalse(interview.view()["undo"])
        self.assert_saved()

    def test_an_edit_that_changes_nothing_is_not_a_step(self):
        interview = self.open()
        for change in (
            interview.retext(0, 2, "Хорошо.  А у тебя?"),
            interview.set_speaker(0, 2, 2),
            interview.undo(),
            interview.redo(),
        ):
            self.assertEqual((change["revision"], change["changed"]), (0, []))
            self.assertFalse(change["undo"])

    # -- turns -----------------------------------------------------------------

    def test_a_turn_is_split_at_the_caret_and_joined_back(self):
        interview = self.open()
        change = interview.split(0, 2, "Хорошо. А ", "у тебя?")
        self.assertEqual(change["order"], [1, 2, 4, 3])
        self.assertEqual([turn["id"] for turn in change["changed"]], [2, 4])
        self.assertEqual(self.texts()[1:3], [(2, "Хорошо. А"), (2, "у тебя?")])
        self.assertEqual([word.id for word in interview.value.transcript.turn(4).words], [6, 7])
        self.assert_saved()
        change = interview.merge(change["revision"], 4)
        self.assertEqual(change["order"], [1, 2, 3])
        self.assertEqual(self.texts()[1], (2, "Хорошо. А у тебя?"))
        self.assert_saved()

    def test_a_split_inside_a_word_cuts_the_word(self):
        interview = self.open()
        interview.split(0, 2, "Хоро", "шо. А у тебя?")
        self.assertEqual(self.texts()[1:3], [(2, "Хоро"), (2, "шо. А у тебя?")])
        first, second = interview.value.transcript.turn(2).words[0], interview.value.transcript.turn(4).words[0]
        self.assertEqual((first.start, second.end), (10.0, 10.8))  # they share the word's time
        self.assert_saved()
        interview.undo()  # one step
        self.assertEqual(self.texts()[1], (2, "Хорошо. А у тебя?"))

    def test_a_split_takes_typing_that_was_not_saved_yet(self):
        interview = self.open()
        interview.split(0, 2, "Хорошо, очень. ", "А у вас?")
        self.assertEqual(self.texts()[1:3], [(2, "Хорошо, очень."), (2, "А у вас?")])
        self.assert_saved()

    def test_a_turn_given_to_another_speaker_stays_a_turn(self):
        interview = self.open()
        change = interview.set_speaker(0, 2, 1)
        self.assertEqual(change["order"], [1, 2, 3])
        self.assertEqual([turn["id"] for turn in change["changed"]], [2])
        self.assertEqual([speaker for speaker, _ in self.texts()], [1, 1, 1])
        self.assert_saved()

    def test_only_turns_by_one_speaker_are_joined(self):
        interview = self.open()
        with self.assertRaises(EditError):
            interview.merge(0, 2)
        interview.set_speaker(0, 2, 1)
        interview.merge(1, 2)
        self.assertEqual(self.texts()[0], (1, "Привет, как дела? Хорошо. А у тебя?"))
        self.assert_saved()

    # -- undo and redo -----------------------------------------------------------

    def test_undo_and_redo_restore_the_text_and_save_it(self):
        interview = self.open()
        interview.retext(0, 2, "Хорошо.")
        interview.retext(1, 2, "Плохо.")
        change = interview.undo()
        self.assertEqual(self.texts()[1], (2, "Хорошо."))
        self.assertEqual([turn["id"] for turn in change["changed"]], [2])
        self.assertTrue(change["undo"] and change["redo"])
        self.assert_saved()
        interview.undo()
        self.assertEqual(self.texts()[1], (2, "Хорошо. А у тебя?"))
        self.assertFalse(interview.view()["undo"])
        self.assert_saved()
        interview.redo()
        interview.redo()
        self.assertEqual(self.texts()[1], (2, "Плохо."))
        self.assertFalse(interview.view()["redo"])
        self.assert_saved()

    def test_each_save_of_typing_is_a_step(self):
        interview = self.open()
        interview.retext(0, 2, "Хорошо. А у")
        interview.retext(1, 2, "Хорошо. А у вас")
        interview.retext(2, 2, "Хорошо. А у вас")  # a save that changes nothing is no step
        interview.retext(2, 2, "Хорошо. А у вас всё?")
        for expected in ("Хорошо. А у вас", "Хорошо. А у", "Хорошо. А у тебя?"):
            interview.undo()
            self.assertEqual(self.texts()[1], (2, expected))
        self.assertFalse(interview.view()["undo"])
        self.assert_saved()

    def test_the_revision_never_repeats(self):
        interview = self.open()
        interview.retext(0, 2, "Хорошо.")
        self.assertEqual(interview.undo()["revision"], 2)
        with self.assertRaises(StaleRevision):
            interview.retext(0, 2, "Плохо.")  # the page still shows the first version
        self.assertEqual(interview.redo()["revision"], 3)

    def test_a_new_edit_ends_redo(self):
        interview = self.open()
        interview.retext(0, 2, "Хорошо.")
        interview.undo()
        change = interview.retext(2, 1, "Привет!")
        self.assertFalse(change["redo"])
        self.assertEqual(interview.redo()["changed"], [])

    def test_a_topic_mark_is_a_step_like_any_other(self):
        interview = self.open()
        marked = interview.set_topic(0, 2, "Work")
        self.assertEqual((marked["revision"], marked["topics"], marked["changed"]), (1, [(2, "Work")], []))
        self.assert_saved()
        # The mark goes with its turn, and comes back with it.
        self.assertEqual(interview.retext(1, 2, "")["topics"], [])
        self.assertEqual(interview.undo()["topics"], [(2, "Work")])
        self.assertEqual(interview.remove_topic(3, 2)["topics"], [])
        self.assertEqual(interview.undo()["topics"], [(2, "Work")])
        self.assertEqual(interview.undo()["topics"], [])
        self.assert_saved()
        with self.assertRaises(EditError):
            interview.set_topic(6, 9, "")

    def test_a_dismissal_is_a_step_and_lapses_when_its_words_are_reworded(self):
        interview = self.open()
        dismissed = interview.dismiss(0, [(2, 3)], Hint.PROOFREADING)
        self.assertEqual((dismissed["revision"], dismissed["changed"], dismissed["undo"]), (1, [], "proofreading"))
        self.assertEqual(len(interview.value.dismissals), 1)
        self.assert_saved()
        interview.retext(1, 1, "Привет, как твои дела?")
        self.assertEqual(interview.value.dismissals, frozenset())
        interview.undo()
        self.assertEqual(len(interview.value.dismissals), 1)
        interview.undo()
        self.assertEqual(interview.value.dismissals, frozenset())
        self.assert_saved()
        with self.assertRaises(EditError):
            interview.dismiss(4, [(3, 4)], Hint.PROOFREADING)

    # -- anonymization -------------------------------------------------------

    def anonymizing(self):
        """An interview of two turns: words 1-5 and 6-8. Zarema (3) and
        Kazan (5) are found in the first, Zarema (6) in the second."""

        return self.open(
            machine_turn(1, "Вчера звонила Зарема из Казани.", 0.0),
            machine_turn(2, "Зарема приедет завтра.", 10.0),
        )

    def test_the_text_is_searched_when_the_tab_asks_and_not_again_for_a_decision(self):
        interview = self.anonymizing()
        self.assertIsNone(interview.view()["anonymization"])
        with self.assertRaises(EditError):
            interview.mask(0, "w3-3", None)  # nothing was searched
        with patch("alumenans.study.open_interview.detect", wraps=detect) as search:
            view = interview.anonymization()["anonymization"]
            self.assertEqual(
                [(group["key"], group["category"], group["pseudonym"], group["decision"]) for group in view["groups"]],
                [("w3-3", "person", "Персона 1", None), ("w5-5", "place", "Место 1", None)],
            )
            masked = interview.mask(0, "w3-3", None)
            interview.anonymization()
            self.assertEqual(search.call_count, 1)
            # The text changed: the findings are those of another text.
            edited = interview.retext(1, 2, "Зарема приедет послезавтра.")
            self.assertIsNone(edited["anonymization"])
            interview.anonymization()
            self.assertEqual(search.call_count, 2)
            interview.anonymization(fresh=True)
            self.assertEqual(search.call_count, 3)

        self.assertEqual((masked["changed"], masked["about"], masked["revision"]), ([], "e1", 1))
        self.assertEqual(
            masked["anonymization"]["groups"][0],
            {
                "key": "e1",
                "at": (0, 2),
                "category": "person",
                "name": "Зарема",
                "named": False,
                "decision": "masked",
                "pseudonym": "Персона 1",
                "typed": False,
                "wordings": ["Зарема"],
                "occurrences": [
                    {"key": "w3-3", "span": (3, 3), "speaker": None, "text": "Зарема", "fixed": True, "shown": "Персона 1"},
                    {"key": "w6-6", "span": (6, 6), "speaker": None, "text": "Зарема", "fixed": True, "shown": "Персона 1"},
                ],
            },
        )
        self.assert_saved()

    def decisions(self, reply):
        """Each group of the anonymization key as (key, decision, pseudonym, the keys of
        its free occurrences)."""

        return [
            (group["key"], group["decision"], group["pseudonym"],
             [occurrence["key"] for occurrence in group["occurrences"] if not occurrence["fixed"]])
            for group in reply["anonymization"]["groups"]
        ]

    def test_decisions_about_groups_are_steps_that_are_saved(self):
        interview = self.anonymizing()
        interview.anonymization()
        interview.mask(0, "w3-3", "Соседка")
        reply = interview.leave_visible(1, "w5-5")
        self.assertEqual(
            self.decisions(reply), [("e1", "masked", "Соседка", []), ("e2", "visible", "Место 1", [])]
        )
        self.assertEqual(reply["anonymization"]["groups"][0]["typed"], True)
        self.assertEqual(reply["anonymization"]["groups"][1]["occurrences"][0]["shown"], None)

        reply = interview.mask(2, "e2", None)
        self.assertEqual(reply["anonymization"]["groups"][1]["occurrences"][0]["shown"], "Места 1.")
        reply = interview.set_category(3, "e2", "place:city")
        self.assertEqual(self.decisions(reply)[1], ("e2", "masked", "Город 1", []))
        # Not personal data: the mentions go, and the wording is listed.
        reply = interview.dismiss(4, [(3, 3), (6, 6)], Hint.PERSONAL_DATA)
        self.assertEqual([group["key"] for group in reply["anonymization"]["groups"]], ["e2"])
        self.assertEqual(reply["anonymization"]["dismissed"], [{"text": "Зарема", "spans": [(3, 3), (6, 6)]}])
        # Put back, the occurrences are free again.
        reply = interview.restore(5, [(3, 3)])
        self.assertEqual(self.decisions(reply)[0], ("w3-3", None, "Персона 1", ["w3-3"]))
        self.assertEqual(reply["anonymization"]["dismissed"], [{"text": "Зарема", "spans": [(6, 6)]}])
        # Marked by hand: masked at once, in a group of its own.
        reply = interview.mark(6, (2, 2), "other")
        self.assertEqual((reply["about"], self.decisions(reply)[0]), ("e3", ("e3", "masked", "[скрыто]", [])))
        reply = interview.join(7, "w3-3", "e3")
        self.assertEqual(
            (reply["about"], self.decisions(reply)), ("e3", [("e3", "masked", "[скрыто]", []), ("e2", "masked", "Город 1", [])])
        )
        self.assert_saved()
        self.assertEqual(len(interview.undo()["anonymization"]["groups"]), 3)
        self.assert_saved()

    def test_a_new_occurrence_of_a_saved_group_is_taken_in(self):
        interview = self.anonymizing()
        interview.anonymization()
        interview.mask(0, "w3-3", None)
        interview.retext(1, 2, "Зарема приедет завтра. Зарема рада.")
        reply = interview.anonymization()
        new = reply["anonymization"]["groups"][0]["occurrences"][-1]["key"]
        self.assertEqual(self.decisions(reply)[0], ("e1", "masked", "Персона 1", [new]))
        reply = interview.take_in(reply["revision"], "e1")
        self.assertEqual(self.decisions(reply)[0], ("e1", "masked", "Персона 1", []))
        self.assert_saved()

    def test_occurrences_are_moved_groups_renamed_and_undo_says_what_it_was_about(self):
        interview = self.anonymizing()
        interview.anonymization()
        reply = interview.move_out(0, "w6-6")
        self.assertEqual(
            (reply["about"], self.decisions(reply)),
            ("e1", [("e1", "masked", "Персона 1", []), ("w5-5", None, "Место 1", ["w5-5"]),
                    ("w6-6", None, "Персона 2", ["w6-6"])]),
        )
        reply = interview.move_occurrence(1, "w6-6", "w5-5")
        self.assertEqual((reply["about"], self.decisions(reply)[1]), ("e2", ("e2", "masked", "Место 1", [])))
        reply = interview.rename(2, "e2", "The town")
        self.assertEqual(
            [(group["name"], group["named"]) for group in reply["anonymization"]["groups"]],
            [("Зарема", False), ("The town", True)],
        )
        # Undo names the group the undone step was about, as it is now.
        self.assertEqual(interview.undo()["about"], "e2")
        self.assertEqual(interview.undo()["about"], "w5-5")
        undone = interview.undo()
        self.assertEqual((undone["about"], self.decisions(undone)[0][0]), ("w3-3", "w3-3"))
        self.assertEqual(interview.redo()["about"], "e1")
        self.assert_saved()

    def test_a_speakers_name_is_an_occurrence_of_the_key(self):
        interview = self.anonymizing()
        self.assertEqual(interview.view()["labels"], [(1, "Собеседник 1"), (2, "Собеседник 2")])
        interview.anonymization()
        named = interview.name_speaker(0, 1, "Зарема")
        # Nothing is decided by the naming: the turns show the name.
        self.assertEqual(named["labels"], [(1, "Зарема"), (2, "Собеседник 2")])
        self.assertEqual(named["names"], [(1, "Зарема")])
        self.assertEqual(self.decisions(named)[0], ("s1", None, "Персона 1", ["s1", "w3-3", "w6-6"]))
        masked = interview.mask(1, "s1", None)
        self.assertEqual(masked["labels"][0], (1, "Персона 1"))
        self.assertEqual(
            masked["anonymization"]["groups"][0]["occurrences"][0],
            {"key": "s1", "span": None, "speaker": 1, "text": "Зарема", "fixed": True, "shown": "Персона 1"},
        )
        self.assertEqual(interview.leave_visible(2, "e1")["labels"][0], (1, "Зарема"))
        self.assertEqual(interview.name_speaker(3, 1, "")["labels"][0], (1, "Собеседник 1"))
        self.assert_saved()

    def test_an_update_names_the_tab_of_the_step_that_undo_would_take_back(self):
        interview = self.anonymizing()
        interview.anonymization()
        interview.set_topic(0, 2, "")
        masked = interview.mask(1, "w5-5", None)
        self.assertEqual((masked["undo"], masked["redo"]), ("anonymization", None))
        # Undo takes the step back wherever it was made: which tab the user
        # is in is the frontend's to know.
        undone = interview.undo()
        self.assertEqual((undone["undo"], undone["redo"], undone["revision"]), ("proofreading", "anonymization", 3))
        undone = interview.undo()
        self.assertEqual((undone["undo"], undone["redo"]), (None, "proofreading"))
        # Without a step to take back, nothing changes.
        self.assertEqual(interview.undo()["revision"], undone["revision"])
        self.assert_saved()

    def test_the_anonymized_text_is_had_only_when_no_occurrence_is_free(self):
        interview = self.anonymizing()
        interview.name_speaker(0, 2, "Анна")
        with self.assertRaises(OpenFindings) as refused:
            interview.anonymized_text("Interview 3")
        self.assertEqual(refused.exception.count, 4)
        interview.mask(1, "w3-3", None)
        interview.dismiss(2, [(5, 5)], Hint.PERSONAL_DATA)
        interview.leave_visible(3, "s2")
        self.assertEqual(
            interview.anonymized_text("Interview 3"),
            ("Interview 3\n\nСобеседник 1: Вчера звонила Персона 1 из Казани.\n\nАнна: Персона 1 приедет завтра.\n", 4),
        )

    def test_what_was_saved_for_others_and_under_what_name(self):
        interview = self.anonymizing()
        self.assertEqual(interview.export(), {"name": "", "leaks": [], "saved": None})
        interview.anonymization()
        interview.mask(0, "w3-3", None)
        interview.set_export_name("Зарема 2")
        self.assertEqual(interview.export()["leaks"], ["Зарема"])
        interview.remember_export(1, "Interview 3-anonymized.txt")
        saved = interview.export()["saved"]
        self.assertEqual((saved["file"], saved["current"]), ("Interview 3-anonymized.txt", True))
        interview.retext(1, 2, "Зарема приедет.")
        self.assertFalse(interview.export()["saved"]["current"])
        # The tab it is on is no step: undo takes back the typing, not the tab.
        interview.set_stage("export")
        interview.undo()
        self.assertEqual((interview.details().stage, interview.export()["saved"]["current"]), ("export", False))

    # -- everything together -------------------------------------------------------

    def test_the_window_may_call_from_any_thread(self):
        interview = self.open()
        failures = []

        def call():
            try:
                interview.retext(0, 2, "Хорошо.")
            except BaseException as error:
                failures.append(error)

        thread = threading.Thread(target=call)
        thread.start()
        thread.join()
        self.assertEqual(failures, [])
        self.assert_saved()

    def test_a_long_run_of_actions_keeps_memory_and_file_the_same(self):
        vocabulary = "да нет вот, это было. Потом мы — ну как-то так".split()
        done = 0
        for seed in range(10):
            generator = random.Random(seed)
            interview = self.open()
            for _ in range(40):
                transcript = interview.value.transcript
                turn = generator.choice(transcript.turns) if transcript.turns else None
                revision = interview.value.revision
                text = " ".join(generator.choices(vocabulary, k=generator.randint(0, 5)))
                actions = [
                    lambda: interview.retext(revision, turn.id if turn else 0, text),
                    lambda: interview.split(
                        revision, turn.id if turn else 0, text, generator.choice(vocabulary)
                    ),
                    lambda: interview.merge(revision, turn.id if turn else 0),
                    lambda: interview.set_speaker(revision, turn.id if turn else 0, generator.randint(1, 3)),
                    lambda: interview.set_topic(revision, turn.id if turn else 0, text),
                    lambda: interview.remove_topic(revision, turn.id if turn else 0),
                    interview.undo,
                    interview.redo,
                ]
                try:
                    change = generator.choice(actions)()
                except EditError:
                    self.assertIs(interview.value.transcript, transcript)
                    continue
                done += change["revision"] != revision
                self.assertEqual(change["order"], [turn.id for turn in interview.value.transcript.turns])
                self.assert_saved()
        self.assertGreater(done, 150)


if __name__ == "__main__":
    unittest.main()
