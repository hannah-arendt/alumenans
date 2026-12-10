"""The session: one value for where the person is, and the one function
that runs an operation on it."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from alumenans import i18n
from alumenans.api import AppApi
from alumenans.document.editing import EditError
from alumenans.session import (
    OPERATIONS,
    Chosen,
    Locked,
    Moved,
    NoStudy,
    Open,
    Preparing,
    Recording,
    Refused,
    Session,
    Study,
    Unlocked,
    operation,
    transition,
)
from alumenans.storage.cipher import StudySecret


def setUpModule():
    previous = i18n.get_language()
    i18n.set_language("en", persist=False)
    globals()["_previous_language"] = previous


def tearDownModule():
    i18n.set_language(_previous_language, persist=False)


class Thing:
    """Stands in for what a state holds open."""

    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class DispatcherTests(unittest.TestCase):
    """With operations made up for the test, on states that hold stand-ins."""

    def setUp(self):
        self.enterContext(patch.dict(OPERATIONS))
        self.session = Session()

    def test_an_operation_runs_only_in_the_states_it_names(self):
        @operation(Unlocked)
        def look(state):
            return {"study": state.study}

        self.assertEqual(self.session.call("look"), {"ok": False, "kind": "refused", "error": "Choose the study folder first."})
        self.session.enter(Locked(Path("somewhere")))
        self.assertEqual(self.session.call("look")["error"], "Open the study with its password first.")
        self.session.enter(Unlocked("a study"))
        self.assertEqual(self.session.call("look"), {"ok": True, "study": "a study"})

    def test_what_is_missing_is_said_by_the_state_the_session_is_in(self):
        @operation(Open)
        def edit(state):
            return {}

        @operation(Chosen, Open)
        def transcribe(state):
            return {}

        @operation(Locked)
        def unlock(state):
            return {}

        self.session.enter(Unlocked(None))
        self.assertEqual(self.session.call("edit")["error"], "No interview is open.")
        self.assertEqual(self.session.call("transcribe")["error"], "Choose an audio or video file first.")
        self.assertEqual(self.session.call("unlock")["error"], "This cannot be done right now.")

    def test_a_transition_puts_the_session_in_another_state(self):
        @transition(NoStudy)
        def choose(state, folder):
            return Moved(Locked(Path(folder)), {"folder": folder})

        self.assertEqual(self.session.call("choose", "here"), {"ok": True, "folder": "here"})
        self.assertEqual(self.session.state, Locked(Path("here")))

    def test_what_the_new_state_does_not_hold_is_closed(self):
        study, interview = Thing(), Thing()
        self.session.enter(Open(study, interview, None))

        self.session.enter(Unlocked(study))
        self.assertEqual((study.closed, interview.closed), (False, True))
        self.session.close()
        self.assertTrue(study.closed)

    def test_an_operation_that_raises_leaves_the_session_where_it_was(self):
        @transition(NoStudy)
        def refuse(state):
            raise Refused("Not like this.")

        @transition(NoStudy)
        def fail(state):
            raise ValueError("boom")

        self.assertEqual(self.session.call("refuse"), {"ok": False, "kind": "refused", "error": "Not like this."})
        # What nobody expected is logged; what is said to the person is not.
        with self.assertLogs("alumenans.session", "ERROR"):
            self.assertEqual(self.session.call("fail"), {"ok": False, "kind": "failed", "error": "boom"})
        self.assertEqual(self.session.state, NoStudy())

    def test_a_move_in_two_steps_is_seen_in_between(self):
        seen = []

        @operation()
        def where(state):
            return {"state": type(state).__name__}

        @transition(Locked)
        def unlock(state):
            def then():
                seen.append(self.session.call("where")["state"])
                return Moved(Unlocked(None), {"done": True})

            return Moved(Preparing(None, None), then=then)

        self.session.enter(Locked(Path("here")))
        self.assertEqual(self.session.call("unlock"), {"ok": True, "done": True})
        self.assertEqual(seen, ["Preparing"])
        self.assertIsInstance(self.session.state, Unlocked)

    def test_arguments_arrive_as_the_types_the_operation_declares(self):
        @operation()
        def take(state, number: int, spans: list[tuple[int, int]], name: str = "nobody", other: int | None = None):
            return {"got": [number, spans, name, other]}

        # As JSON brings them: a number as text, pairs as lists, null for what is left out.
        self.assertEqual(self.session.call("take", "3", [[1, 2.0]], None, None)["got"], [3, [(1, 2)], "nobody", None])
        self.assertEqual(self.session.call("take", 3, [], "Anna", 7)["got"], [3, [], "Anna", 7])
        # A call the operation cannot make sense of is the page's mistake, and is logged.
        for wrong in ((), ("three", []), (3, [[1]]), (3, [], 5), (3, [], "x", 1, "one too many"), (True, [])):
            with self.subTest(arguments=wrong), self.assertLogs("alumenans.session", "ERROR"):
                self.assertEqual(self.session.call("take", *wrong)["kind"], "failed")

    def test_an_edit_that_does_not_fit_is_refused_in_the_person_s_language(self):
        @operation()
        def join(state):
            raise EditError("turns 1 and 2 overlap", reason="edit.turns_overlap")

        @operation()
        def find(state):
            raise EditError("no turn 7")

        # The message that names turns by number goes to the log.
        with self.assertLogs("alumenans.session", "WARNING") as logged:
            self.assertEqual(
                self.session.call("join")["error"], "These turns were spoken at the same time, so they can't be joined."
            )
            self.assertEqual(self.session.call("find")["error"], "This change cannot be made here.")
        self.assertIn("no turn 7", logged.output[1])

    def test_a_reply_that_says_no_has_a_kind(self):
        @operation()
        def start(state):
            return {"ok": False, "error": "Busy."}

        self.assertEqual(self.session.call("start"), {"ok": False, "kind": "refused", "error": "Busy."})

    def test_the_shell_is_given_to_the_operation_that_asks_for_it(self):
        @operation()
        def ask(state, question, *, shell):
            return {"answer": f"{shell}: {question}"}

        self.assertEqual(Session("the shell").call("ask", "why")["answer"], "the shell: why")


class ApiTests(unittest.TestCase):
    def test_the_page_can_reach_the_operations_and_nothing_else(self):
        api = AppApi(None)
        # As pywebview sees it: every name without an underscore in front.
        public = [name for name in dir(api) if not name.startswith("_")]
        self.assertEqual(public, sorted(OPERATIONS))
        self.assertGreater(len(public), 40)

    def test_the_models_download_is_a_state_the_page_can_ask_about(self):
        with tempfile.TemporaryDirectory() as folder, patch("alumenans.storage.cipher.KDF_ITERATIONS", 10), patch(
            "alumenans.operations.study.LAST_FOLDER", Path(folder, ".last-folder")
        ):
            study_folder = Path(folder, "study")
            study_folder.mkdir()
            transcriber = MagicMock()
            transcriber.status.return_value = {"status": "idle"}
            api = AppApi(transcriber)
            said = []

            def prepare(language, progress):
                progress("Downloading the model")
                said.append(api.models_state()["message"])
                said.append(api.study_words()["error"])
                return None

            with patch("alumenans.models.prepare", side_effect=prepare):
                api.study_open(str(study_folder))
                self.assertTrue(api.study_create("a long password", "ru")["ok"])
            # While the models come, the study is not open yet.
            self.assertEqual(said, ["Downloading the model", "Open the study with its password first."])
            self.assertEqual(api.models_state()["message"], "")
            self.assertEqual(api.study_words(), {"ok": True, "words": []})
            api._session.close()


class StudyTests(unittest.TestCase):
    def test_a_study_is_in_the_language_its_file_says(self):
        with tempfile.TemporaryDirectory() as folder:
            secret = StudySecret(os.urandom(16), os.urandom(32))
            Study.open(Path(folder), secret, "en").close()
            again = Study.open(Path(folder), secret)
            self.addCleanup(again.close)
            self.assertEqual(again.language.code, "en")

    def test_a_recording_is_its_files_in_order(self):
        recording = Recording.of(["b.m4a", Path("a.m4a")])
        self.assertEqual(recording.paths, (Path("b.m4a"), Path("a.m4a")))
        self.assertEqual(recording.first, Path("b.m4a"))


if __name__ == "__main__":
    unittest.main()
