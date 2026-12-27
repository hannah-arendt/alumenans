"""The session: one value for where the person is, and the one function
that runs an operation on it."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from alumenans import i18n
from alumenans.api import AppApi
from alumenans.errors import UserError
from alumenans.session import (
    OPERATIONS,
    Chosen,
    Locked,
    Moved,
    NoStudy,
    Open,
    Preparing,
    Refused,
    Session,
    Unlocked,
    operation,
    transition,
)
from alumenans.study.open_study import OpenStudy
from alumenans.study.recording import Recording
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
        self.session.enter(Unlocked("a study", None))
        self.assertEqual(self.session.call("look"), {"ok": True, "study": "a study"})

    def test_what_is_missing_is_said_by_the_state_the_session_is_in(self):
        @operation(Open)
        def edit(state):
            return {}

        @operation(Chosen, Open)
        def listen(state):
            return {}

        @operation(Locked)
        def unlock(state):
            return {}

        self.session.enter(Unlocked(None))
        self.assertEqual(self.session.call("edit")["error"], "No interview is open.")
        self.assertEqual(self.session.call("listen")["error"], "Choose an audio or video file first.")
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

        self.session.enter(Unlocked(study, None))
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

    def test_an_error_for_the_user_is_a_reply_of_its_kind(self):
        class Unreadable(UserError):
            """Raised below the operations, by code that knows no session."""

        class Mistyped(UserError):
            kind = "wrong_password"

        @operation(NoStudy)
        def read(state):
            raise Unreadable("The file cannot be read.")

        @operation(NoStudy)
        def unlock(state):
            raise Mistyped("Wrong password.")

        with self.assertNoLogs("alumenans.session", "ERROR"):
            self.assertEqual(
                self.session.call("read"), {"ok": False, "kind": "refused", "error": "The file cannot be read."}
            )
            self.assertEqual(
                self.session.call("unlock"), {"ok": False, "kind": "wrong_password", "error": "Wrong password."}
            )

    def test_what_a_transition_starts_begins_once_the_session_is_in_the_new_state(self):
        seen = []

        @operation()
        def where(state):
            return {"state": type(state).__name__}

        @transition(Locked)
        def unlock(state):
            return Moved(Preparing(None, None), {"begun": True}, lambda: seen.append(self.session.call("where")["state"]))

        @transition(Locked)
        def fail_to_start(state):
            return Moved(Preparing(None, None), then=lambda: Moved(state, {"ok": False, "error": "No."}))

        locked = Locked(Path("here"))
        self.session.enter(locked)
        self.assertEqual(self.session.call("fail_to_start"), {"ok": False, "kind": "refused", "error": "No."})
        self.assertIs(self.session.state, locked)
        self.assertEqual(self.session.call("unlock"), {"ok": True, "begun": True})
        self.assertEqual(seen, ["Preparing"])

    def test_a_thread_moves_the_session_on_only_from_the_state_it_started_in(self):
        preparing = Preparing(None, None)
        self.session.enter(preparing)
        self.session.move(preparing, lambda: Unlocked(None))
        self.assertIsInstance(self.session.state, Unlocked)
        # The person chose another folder meanwhile: what the thread was for is gone.
        self.session.move(preparing, lambda: self.fail("not from here"))
        self.assertIsInstance(self.session.state, Unlocked)

    def test_the_window_is_told_the_session_when_an_operation_moved_it(self):
        session = Session(view=lambda session: {"version": session.version, "state": type(session.state).__name__})

        @transition(NoStudy)
        def choose(state, folder: str = ""):
            return Moved(Locked(Path(folder))) if folder else {"cancelled": True}

        self.assertEqual(session.call("choose"), {"ok": True, "cancelled": True})
        self.assertEqual(session.call("choose", "here"), {"ok": True, "session": {"version": 1, "state": "Locked"}})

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

    def test_a_reply_that_says_no_has_a_kind(self):
        @operation()
        def start(state):
            return {"ok": False, "error": "Busy."}

        self.assertEqual(self.session.call("start"), {"ok": False, "kind": "refused", "error": "Busy."})

    def test_the_window_is_given_to_the_operation_that_asks_for_it(self):
        @operation()
        def ask(state, question, *, window):
            return {"answer": f"{window}: {question}"}

        self.assertEqual(Session("the window").call("ask", "why")["answer"], "the window: why")


class ApiTests(unittest.TestCase):
    def test_the_page_can_reach_the_operations_and_nothing_else(self):
        api = AppApi(None)
        # As pywebview sees it: every name without an underscore in front.
        public = [name for name in dir(api) if not name.startswith("_")]
        self.assertEqual(public, sorted(OPERATIONS))
        self.assertGreater(len(public), 40)


class StudyTests(unittest.TestCase):
    def test_a_study_is_in_the_language_its_file_says(self):
        with tempfile.TemporaryDirectory() as folder:
            secret = StudySecret(os.urandom(16), os.urandom(32))
            OpenStudy.new(Path(folder), secret, "en").close()
            again = OpenStudy.open(Path(folder), secret)
            self.addCleanup(again.close)
            self.assertEqual(again.language.code, "en")

    def test_a_recording_is_its_files_in_order(self):
        recording = Recording.of(["b.m4a", Path("a.m4a")])
        # Resolved: a file is the same file however it was reached.
        self.assertEqual(recording.paths, (Path("b.m4a").resolve(), Path("a.m4a").resolve()))
        self.assertEqual(recording.first, Path("b.m4a").resolve())


if __name__ == "__main__":
    unittest.main()
