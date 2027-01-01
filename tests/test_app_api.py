#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import os
import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from alumenans.api import AppApi
from alumenans import i18n, languages
from alumenans.anonymization.findings import detect
from alumenans.document.speech_table import SpeechTable
from alumenans.jobs import Ended
from alumenans.session import Chosen, Locked, Open, Preparing, Transcribing, Unlocked
from alumenans.study.open_study import OpenStudy
from alumenans.study.recording import Recording
from alumenans.storage.cipher import StudySecret
from alumenans.storage.interview_store import InterviewStore
from alumenans.window import Window

from tests.test_detection_findings import without_models


def transcription(*turns):
    """A transcription result: (speaker, text) turns, one word per second."""

    result_turns = []
    for number, (speaker, text) in enumerate(turns):
        start = 10.0 * number
        result_turns.append(
            {
                "speaker": speaker,
                "words": [
                    {"text": word, "start": start + index, "end": start + index + 0.8}
                    for index, word in enumerate(text.split())
                ],
            }
        )
    return {
        "duration": 10.0 * len(turns),
        "turns": result_turns,
    }


def setUpModule():
    # These tests check Russian interface messages.
    previous = i18n.get_language()
    i18n.set_language("ru", persist=False)
    globals()["_previous_language"] = previous


def tearDownModule():
    i18n.set_language(_previous_language, persist=False)


class FakeJob:
    """Stands in for a job. It ends as `end` says: the moment it is
    started, on a thread of its own, or, if `held`, when it is closed."""

    def __init__(self, end: Ended, held: bool = False, before=lambda: None):
        self.end = end
        self.held = held
        # Called on the job's thread before the job ends.
        self.before = before
        self.closed = False
        self._ended = None

    def start(self, ended):
        self._ended = ended
        if not self.held:
            threading.Thread(target=self._finish, args=(self.end,), daemon=True).start()

    def _finish(self, end):
        self.before()
        self._ended(end)

    def progress(self):
        return {"message": "Working", "fraction": 0.25, "started_at": 1.0}

    def close(self):
        if self.held and not self.closed and self._ended:
            threading.Thread(target=self._ended, args=(Ended("stopped"),), daemon=True).start()
        self.closed = True


class FakeTranscriber:
    """Stands in for the function that makes the transcription job. The job
    ends the moment it is started: with `result` as the transcript, or as
    `outcome` says. With `held`, it runs until it is closed."""

    def __init__(self):
        self.started = None
        self.result = None
        self.outcome = "done"
        self.held = False
        self.job = None

    def __call__(self, paths, language, speakers):
        self.started = (paths, speakers)
        end = {
            "done": Ended("done", {"type": "result", "transcript": self.result}),
            "error": Ended("failed", error="The worker stopped."),
            "cancelled": Ended("stopped"),
        }[self.outcome]
        self.job = FakeJob(end, self.held)
        return self.job


def settled(session, *waiting):
    """The state the session is in once it has left the states that end by themselves."""

    deadline = time.monotonic() + 10
    while isinstance(session.state, waiting or (Preparing, Transcribing)):
        if time.monotonic() > deadline:
            raise AssertionError(f"the session stayed in {session.state}")
        time.sleep(0.005)
    return session.state


class AppApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.home = Path(self.temporary.name).resolve()
        self.media = self.home / "интервью.m4a"
        self.media.touch()
        self.transcriber = self.enterContext(patch("alumenans.operations.recording._transcriber", FakeTranscriber()))
        # The search runs with the detectors that need no model.
        self.enterContext(
            patch(
                "alumenans.study.open_interview.detect",
                lambda transcript, language: detect(transcript, without_models(language)),
            )
        )
        self.window = Window()
        self.api = AppApi(self.window)
        self.session = self.api._session
        # Listing a study remembers its folder; never in the real install folder.
        self.enterContext(patch("alumenans.operations.study.LAST_FOLDER", Path(self.temporary.name, ".last-folder")))
        # An unlocked study with a recording chosen: a state is a value.
        self.secret = StudySecret(os.urandom(16), os.urandom(32))
        self.study = OpenStudy.new(self.home, self.secret, "ru")
        self.session.enter(Chosen(self.study, Recording.of([self.media])))

    def tearDown(self):
        self.session.close()
        self.temporary.cleanup()

    def listing(self):
        """The study as the window is told it."""

        return self.api.study_view()["study"]

    def interview_files(self):
        return [item.name for item in Path(self.temporary.name).glob("*.interview.alumenans")]

    def transcribed(self, *turns, name=""):
        """Transcribes the chosen recording into these turns, and returns the interview that opens."""

        self.transcriber.result = transcription(*turns)
        self.assertTrue(self.api.transcribe(2, name)["ok"])
        self.assertIsInstance(settled(self.session), Open)
        return self.api.interview_view()

    def entry(self, name=None):
        """The line, in the study's list, of the interview called so."""

        [entry] = [item for item in self.listing()["interviews"] if item["name"] == (name or self.media.stem)]
        return entry

    def key(self, name=None):
        return self.entry(name)["key"]

    def names(self):
        return [entry["name"] for entry in self.listing()["interviews"]]

    def saving_to(self, target):
        """The window, with a save dialog in which the person chooses `target`."""

        class Webview:
            asked = None

            def create_file_dialog(webview, kind, **options):
                webview.asked = options
                return target and str(target)

        self.window.webview = Webview()
        return self.window.webview

    def texts_of_the_file(self):
        """The turns in the one interview file of the study, as it stands."""

        [file] = Path(self.temporary.name).glob("*.interview.alumenans")
        store = InterviewStore.open(file, self.secret)
        try:
            return [turn.text for turn in store.load().transcript.turns]
        finally:
            store.close()

    def texts(self, state):
        return [
            " ".join(word["text"] for word in turn["words"])
            for turn in state["transcript"]["changed"]
        ]

    def test_transcription_needs_an_unlocked_study(self):
        self.session.enter(Locked(Path(self.temporary.name)))

        response = self.api.transcribe(2)

        self.assertFalse(response["ok"])
        self.assertEqual(response["error"], i18n.t("api.study_locked"))
        self.assertIsNone(self.transcriber.started)

    def test_a_transcription_is_of_all_the_parts_with_the_speakers_asked_for(self):
        self.transcriber.result = transcription((1, "Да."))
        response = self.api.transcribe(4)

        self.assertTrue(response["ok"])
        # The window is told where the session is now with the reply.
        self.assertEqual(response["session"]["state"], "transcribing")
        # A recording is always passed as a list of parts: an interrupted
        # interview consists of several files, but it's one conversation.
        self.assertEqual(self.transcriber.started, ([self.media], 4))

    def test_a_finished_transcription_is_an_open_interview_in_its_file(self):
        # The window runs every call to the application on a new thread.
        # The threads here outlive their calls, so that no two calls can be
        # given the same thread identifier.
        finished = threading.Event()
        self.addCleanup(finished.set)

        def call(method, *arguments):
            replies = queue.Queue()

            def run():
                replies.put(method(*arguments))
                finished.wait()

            threading.Thread(target=run, daemon=True).start()
            return replies.get(timeout=10)

        self.transcriber.result = transcription((1, "Как вас зовут ?"), (2, "Меня зовут Анна.."))
        self.assertTrue(call(self.api.transcribe, 2, "Анна, вторая встреча")["ok"])
        settled(self.session)
        created = call(self.api.interview_view)

        # The fresh transcription is shown as the speech model wrote it.
        self.assertEqual(self.texts(created), ["Как вас зовут ?", "Меня зовут Анна.."])
        self.assertEqual(created["stage"], "proofreading")
        # The file is called after the recording, the interview as the person said.
        self.assertEqual(self.interview_files(), ["интервью.interview.alumenans"])
        self.assertEqual(self.names(), ["Анна, вторая встреча"])
        marked = call(self.api.interview_set_topic, 0, 2, "Name")
        self.assertEqual((marked["ok"], marked["topics"]), (True, [(2, "Name")]))
        self.assertEqual(call(self.api.interview_remove_topic, 0, 2)["kind"], "stale")
        # Opened again from the study's list, it is as it was left.
        key = self.key("Анна, вторая встреча")
        self.assertEqual(call(self.api.open_interview, key)["session"]["state"], "open")
        loaded = call(self.api.interview_view)
        self.assertEqual(loaded["same_letters"], {"ё": "е"})
        self.assertEqual(loaded["transcript"]["topics"], [(2, "Name")])
        self.assertEqual(self.texts(loaded), ["Как вас зовут ?", "Меня зовут Анна.."])

    def test_a_transcription_that_does_not_finish_leaves_the_recording_chosen(self):
        for outcome, problem in (("error", "The worker stopped."), ("cancelled", "")):
            with self.subTest(outcome=outcome):
                self.transcriber.outcome = outcome
                self.assertTrue(self.api.transcribe(2)["ok"])
                state = settled(self.session)
                self.assertIsInstance(state, Chosen)
                self.assertEqual(state.problem, problem)
                self.assertEqual(self.api.progress(-1)["session"]["problem"], problem)
        self.assertEqual(self.interview_files(), [])

    def test_a_transcription_that_the_user_stops_leaves_the_recording_chosen(self):
        self.transcriber.held = True
        self.assertEqual(self.api.transcribe(2)["session"]["state"], "transcribing")
        self.assertEqual(self.api.progress(-1)["job"]["fraction"], 0.25)

        self.assertTrue(self.api.stop_job()["ok"])

        state = settled(self.session)
        self.assertIsInstance(state, Chosen)
        self.assertEqual(state.problem, "")
        self.assertTrue(self.transcriber.job.closed)
        self.assertIsNone(self.api.progress(-1)["job"])
        self.assertEqual(self.interview_files(), [])

    def test_a_transcription_that_ends_without_a_transcript_is_a_failure(self):
        self.transcriber.result = None
        self.assertTrue(self.api.transcribe(2)["ok"])

        state = settled(self.session)
        self.assertIsInstance(state, Chosen)
        self.assertEqual(state.problem, i18n.t("transcription.no_result"))

    def test_stopping_when_no_job_runs_does_nothing(self):
        self.assertEqual(self.api.stop_job(), {"ok": True})
        self.assertIsInstance(self.session.state, Chosen)

    def test_an_interview_that_cannot_be_written_leaves_the_recording_chosen(self):
        self.transcriber.result = transcription((1, "Да."))
        with patch("alumenans.storage.interview_store.InterviewStore.create", side_effect=ValueError("boom")):
            with self.assertLogs("alumenans.operations.recording", "ERROR") as logged:
                self.api.transcribe(2)
                state = settled(self.session)
        self.assertEqual((type(state), state.problem), (Chosen, "boom"))
        self.assertIn("Traceback", logged.output[0])

    def test_a_recording_without_saved_work_is_chosen_to_be_transcribed(self):
        self.session.enter(Unlocked(self.study))

        self.assertEqual(self.api.open_interview(self.key())["session"]["state"], "chosen")
        self.assertEqual([path.name for path in self.session.recording().paths], [self.media.name])
        self.assertFalse(self.api.interview_set_stage("export")["ok"])
        self.assertEqual(self.interview_files(), [])
        self.assertFalse(self.api.open_interview("no such interview")["ok"])

    def test_the_work_opens_without_its_recording(self):
        self.transcribed((1, "Как вас зовут?"))
        key = self.key()
        self.media.unlink()

        opened = self.api.open_interview(key)

        self.assertTrue(opened["ok"], opened)
        self.assertNotIn("recording", opened["session"])
        self.assertEqual(self.texts(self.api.interview_view()), ["Как вас зовут?"])
        self.assertIsNone(self.session.recording())

    def test_a_recording_outside_the_study_folder_is_found_again(self):
        elsewhere = tempfile.TemporaryDirectory()
        self.addCleanup(elsewhere.cleanup)
        outside = Path(elsewhere.name, "снаружи.m4a").resolve()
        outside.touch()
        self.session.enter(Chosen(self.study, Recording.of([outside])))
        self.transcriber.result = transcription((1, "Да."))
        self.api.transcribe(2)
        settled(self.session)
        self.session.enter(Unlocked(self.study))

        # The interview knows where its recording was, and the list offers it with it.
        entry = self.entry(outside.stem)
        self.assertEqual(entry["paths"], [str(outside)])
        self.assertIn("recording", self.api.open_interview(entry["key"])["session"])
        self.assertEqual(self.session.recording().first.name, outside.name)

        # A recording that is gone from there is no recording: the work opens without it.
        self.session.enter(Unlocked(self.study))
        outside.unlink()
        self.assertNotIn("recording", self.api.open_interview(entry["key"])["session"])

    def test_an_interview_in_another_language_than_the_study_is_not_opened(self):
        self.transcribed((1, "Как вас зовут?"))
        key = self.key()
        self.session.enter(Unlocked(self.study))
        with patch.object(self.study, "language", languages.Language("en", {})):
            # The list does not have it, and says why.
            opened = self.api.open_interview(key)
            problems = self.study.look().unreadable
        self.assertEqual((opened["ok"], opened["kind"]), (False, "refused"))
        self.assertEqual(len(problems), 1)
        self.assertIn(i18n.t("interview.other_language"), problems[0])
        self.assertIsInstance(self.session.state, Unlocked)

    def test_transcribing_again_replaces_the_work(self):
        self.transcribed((1, "Как вас зовут?"), (2, "Анна."))
        self.assertTrue(self.api.interview_retext(0, 2, "Анна Петровна.")["ok"])

        self.api.rename_interview(self.key(), "Анна")
        self.api.interview_set_stage("anonymization")
        self.transcriber.result = transcription((1, "Как вас зовут? Анна."))
        self.assertEqual(self.api.transcribe(1)["kind"], "refused")  # not by the way: it is asked for by name
        self.assertTrue(self.api.transcribe_again(self.key("Анна"), 1)["ok"])
        self.assertEqual(self.transcriber.started, ([self.media], 1))
        self.assertIsInstance(settled(self.session), Open)

        # The same interview, under the same name, from the start.
        again = self.api.interview_view()
        self.assertEqual((self.texts(again), again["stage"]), (["Как вас зовут? Анна."], "proofreading"))
        self.assertEqual(len(self.interview_files()), 1)
        self.assertEqual(self.names(), ["Анна"])

    def test_an_interview_of_the_list_is_transcribed_again_without_being_opened(self):
        self.transcribed((1, "Как вас зовут?"))
        self.session.enter(Unlocked(self.study))
        self.transcriber.result = transcription((1, "Да."))
        self.assertTrue(self.api.transcribe_again(self.key(), 3)["ok"])
        self.assertIsInstance(settled(self.session), Open)
        self.assertEqual(self.texts(self.api.interview_view()), ["Да."])
        self.assertEqual(len(self.interview_files()), 1)
        # Without its recording there is nothing to transcribe.
        self.media.unlink()
        self.assertFalse(self.api.transcribe_again(self.key(), 2)["ok"])

    # -- the list, and names -----------------------------------------------------

    def test_a_recording_is_an_interview_of_its_own_whatever_its_name(self):
        # Nothing is read out of file names: these used to be two parts of one interview.
        for name in ("Study_AB_3_Anna1.m4a", "Study_AB_3_Anna2.m4a", "10.m4a", "2.m4a"):
            Path(self.temporary.name, name).touch()
        # In the order of the names, a number by its value.
        self.assertEqual(self.names(), ["2", "10", "Study_AB_3_Anna1", "Study_AB_3_Anna2", "интервью"])
        self.assertEqual(self.listing()["title"], self.home.name)

    def test_the_parts_of_an_interrupted_interview_are_joined_by_the_person(self):
        second = self.home / "продолжение.m4a"
        second.touch()
        window = self.saving_to(second)
        added = self.api.add_part()
        self.assertEqual(window.asked["directory"], str(self.home))
        self.assertEqual([part["name"] for part in added["session"]["recording"]["parts"]], [self.media.name, second.name])
        self.assertTrue(self.api.add_part()["cancelled"])  # the same file again adds nothing
        self.transcribed((1, "Да."))
        self.assertEqual(self.transcriber.started[0], [self.media, second])
        # The interview has both files, and neither is a recording without work any more.
        self.assertEqual(self.names(), ["интервью"])
        self.assertEqual(self.entry()["paths"], [str(self.media), str(second)])

    def moved_away(self, *names):
        """An interview transcribed from files with these names, which are
        now in another folder; returns where they are."""

        files = [self.home / name for name in names]
        for file in files:
            file.touch()
        self.session.enter(Chosen(self.study, Recording.of([self.media, *files])))
        self.transcribed((1, "Да."))
        self.session.enter(Unlocked(self.study))
        elsewhere = self.home / "elsewhere"
        elsewhere.mkdir()
        moved = [file.rename(elsewhere / file.name) for file in [self.media, *files]]
        self.assertEqual(self.entry()["paths"], [])
        return moved

    def test_an_interview_is_told_where_its_recording_was_moved_to(self):
        first, second = self.moved_away("часть 2.m4a")
        self.saving_to(None)
        self.assertTrue(self.api.find_recording(self.key())["cancelled"])
        # One file is pointed at, and the other part is found beside it.
        self.saving_to(second)
        found = self.api.find_recording(self.key())
        self.assertEqual((found["ok"], found["cancelled"]), (True, False))
        self.assertEqual(self.entry()["paths"], [str(first), str(second)])
        self.assertEqual(found["study"]["interviews"][0]["paths"], [str(first), str(second)])
        # It opens with its sound.
        self.assertTrue(self.api.open_interview(self.key())["ok"])
        self.assertEqual(self.session.state.recording.paths, (first, second))

    def test_a_recording_of_another_length_is_asked_about_first(self):
        [moved] = self.moved_away()
        renamed = moved.rename(moved.with_name("other.m4a"))
        self.saving_to(renamed)
        # The interview was transcribed from ten seconds of sound.
        with patch("alumenans.media.duration", return_value=75.0):
            found = self.api.find_recording(self.key())
        self.assertEqual((found["files"], found["was"], found["now"]), ([str(renamed)], 10.0, 75.0))
        self.assertEqual(self.entry()["paths"], [])
        self.assertTrue(self.api.attach_recording(self.key(), found["files"])["ok"])
        self.assertEqual(self.entry()["paths"], [str(renamed)])
        # A length read a little differently is the same recording.
        again = renamed.rename(renamed.with_name("again.m4a"))
        self.saving_to(again)
        with patch("alumenans.media.duration", return_value=10.4):
            self.assertNotIn("files", self.api.find_recording(self.key()))
        self.assertEqual(self.entry()["paths"], [str(again)])

    def test_the_recording_of_one_interview_is_not_given_to_another(self):
        self.transcribed((1, "Да."))
        other = self.home / "other.m4a"
        other.touch()
        self.session.enter(Chosen(self.study, Recording.of([other])))
        self.transcribed((1, "Нет."))
        self.session.enter(Unlocked(self.study))
        other.unlink()
        self.saving_to(self.media)
        refused = self.api.find_recording(self.key("other"))
        self.assertEqual(refused["kind"], "refused")
        self.assertIn("интервью", refused["error"])
        self.assertEqual(self.entry("other")["paths"], [])

    def test_an_open_interview_given_its_recording_is_closed_to_open_with_it(self):
        [moved] = self.moved_away()
        key = self.key()
        self.assertTrue(self.api.open_interview(key)["ok"])
        self.assertIsNone(self.session.state.recording)
        self.saving_to(moved)
        self.assertEqual(self.api.find_recording(key)["session"]["state"], "unlocked")
        self.assertEqual(self.entry()["paths"], [str(moved)])

    def test_a_recording_from_elsewhere_is_not_replaced_by_a_file_of_its_name_in_the_study(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            outside = Path(elsewhere).resolve() / "rec1.m4a"
            outside.touch()
            self.session.enter(Chosen(self.study, Recording.of([outside])))
            self.transcribed((1, "Да."))
            self.session.enter(Unlocked(self.study))
            self.assertEqual(self.entry("rec1")["paths"], [str(outside)])
            outside.unlink()
        # Another recording that happens to be called the same.
        (self.home / "rec1.m4a").touch()
        with_work, without = [entry for entry in self.listing()["interviews"] if entry["name"] == "rec1"]
        self.assertEqual((bool(with_work["project"]), with_work["paths"]), (True, []))
        self.assertEqual((without["project"], without["paths"]), ("", [str(self.home / "rec1.m4a")]))

    def test_transcribing_a_recording_that_has_work_is_refused(self):
        self.transcribed((1, "Да."))
        # However the session came to hold the recording as a chosen one.
        self.session.enter(Chosen(self.study, Recording.of([self.media])))
        self.transcriber.started = None
        self.assertEqual(self.api.transcribe(2)["kind"], "refused")
        self.assertIsNone(self.transcriber.started)
        self.assertEqual(self.texts_of_the_file(), ["Да."])

    def test_a_stopped_transcription_anew_leaves_the_work_and_chooses_nothing(self):
        self.transcribed((1, "Да."))
        for outcome, problem in (("error", "The worker stopped."), ("cancelled", "")):
            with self.subTest(outcome=outcome):
                self.transcriber.outcome = outcome
                self.assertTrue(self.api.transcribe_again(self.key(), 2)["ok"])
                state = settled(self.session)
                self.assertIsInstance(state, Unlocked)
                self.assertEqual(state.problem, problem)
                self.assertEqual(self.api.progress(0)["session"]["problem"], problem)
                self.assertEqual(self.texts_of_the_file(), ["Да."])

    def test_a_part_that_is_another_interviews_recording_is_refused(self):
        self.transcribed((1, "Да."))
        other = self.home / "other.m4a"
        other.touch()
        self.session.enter(Chosen(self.study, Recording.of([other])))
        self.saving_to(self.media)
        refused = self.api.add_part()
        self.assertEqual(refused["kind"], "refused")
        self.assertEqual(self.session.state.recording.paths, (other,))

    def test_a_name_with_a_digit_that_is_no_number_is_listed(self):
        self.transcribed((1, "Да."))
        self.assertTrue(self.api.rename_interview(self.key(), "Room 12\u00b2")["ok"])
        self.assertEqual(self.names(), ["Room 12\u00b2"])

    def test_transcribing_again_remembers_that_the_text_was_saved(self):
        group = self.anonymized()
        self.api.interview_export()
        self.api.interview_mask(0, group["key"])
        self.saving_to(Path(self.temporary.name, "saved.txt"))
        self.assertTrue(self.api.interview_save_text()["ok"])
        self.api.study_view()
        at = self.entry("Анна")["exported_at"]
        self.assertTrue(at)
        self.transcriber.result = transcription((1, "Да."))
        self.assertTrue(self.api.transcribe_again(self.key("Анна"), 2)["ok"])
        self.assertIsInstance(settled(self.session), Open)
        saved = self.api.interview_export()["export"]["saved"]
        self.assertEqual((saved["file"], saved["at"], saved["current"]), ("saved.txt", at, False))
        self.assertFalse(self.entry("Анна")["exported"])

    def test_the_line_of_a_forgotten_interview_names_the_file_that_was_saved(self):
        group = self.anonymized()
        self.api.interview_export()
        self.api.interview_mask(0, group["key"])
        self.saving_to(Path(self.temporary.name, "Интервью 1-anonymized.txt"))
        self.assertTrue(self.api.interview_save_text()["ok"])
        # The name for export is changed after the text was given out.
        self.api.interview_set_export_name("Интервью 7")
        forgotten = self.api.delete_interview(self.key("Анна"))
        self.assertEqual(forgotten["study"]["interviews"][-1]["name"], "Интервью 1-anonymized.txt")

    def test_a_deletion_that_fails_half_way_still_tells_where_the_session_is(self):
        self.transcribed((1, "Да."))
        key = self.key()
        with patch.object(OpenStudy, "look", side_effect=[self.study.look(), RuntimeError("no list")]):
            with self.assertLogs("alumenans.operations.study", "ERROR"):
                failed = self.api.delete_interview(key)
        self.assertEqual((failed["ok"], failed["session"]["state"]), (False, "unlocked"))

    def test_the_person_renames_the_study_and_an_interview(self):
        self.transcribed((1, "Да."))
        renamed = self.api.rename_interview(self.key(), "  Анна,   вторая встреча ")
        self.assertEqual(renamed["study"]["interviews"][0]["name"], "Анна, вторая встреча")
        self.assertEqual(self.interview_files(), ["интервью.interview.alumenans"])
        self.assertFalse(self.api.rename_interview(self.key("Анна, вторая встреча"), " ")["ok"])
        self.assertEqual(self.api.study_rename("Волонтёры")["study"]["title"], "Волонтёры")
        self.assertFalse(self.api.study_rename("x" * 121)["ok"])
        # A recording without work has no name to change yet.
        other = Path(self.temporary.name, "другое.m4a")
        other.touch()
        self.api.study_view()
        self.assertFalse(self.api.rename_interview(self.key("другое"), "Борис")["ok"])

    def test_an_interview_opens_on_the_tab_it_was_left_on(self):
        self.transcribed((1, "Да."))
        self.assertTrue(self.api.interview_set_stage("anonymization")["ok"])
        with self.assertLogs("alumenans.session", "ERROR"):
            self.assertFalse(self.api.interview_set_stage("coding")["ok"])
        # The list says so once it is looked at again.
        self.assertEqual(self.api.study_view()["study"]["interviews"][0]["stage"], "anonymization")
        self.api.open_interview(self.key())
        self.assertEqual(self.api.interview_view()["stage"], "anonymization")

    # -- export, and deleting ------------------------------------------------------

    def anonymized(self):
        """An open interview in which a name was found and masked."""

        self.transcribed((1, "Как вас зовут?"), (2, "Меня зовут Анна."), name="Анна")
        [group] = self.api.interview_anonymization()["anonymization"]["groups"]
        return group

    def test_the_name_for_export_is_made_up_and_checked_against_what_is_masked(self):
        group = self.anonymized()
        export = self.api.interview_export()["export"]
        # Never the name the interview is worked on under.
        self.assertEqual(export, {"name": "Интервью 1", "leaks": [], "saved": None})
        self.assertEqual(self.api.interview_export()["export"]["name"], "Интервью 1")
        self.api.interview_mask(0, group["key"])
        named = self.api.interview_set_export_name("Разговор с Анной 3")["export"]
        self.assertEqual((named["name"], named["leaks"]), ("Разговор с Анной 3", ["Анной"]))
        self.assertFalse(self.api.interview_set_export_name("")["ok"])
        # The next interview of the study gets the next free number.
        self.api.interview_set_export_name("Интервью 1")
        other = Path(self.temporary.name, "другое.m4a")
        other.touch()
        self.session.enter(Chosen(self.study, Recording.of([other])))
        self.transcribed((1, "Да."))
        self.assertEqual(self.api.interview_export()["export"]["name"], "Интервью 2")

    def test_the_anonymized_text_is_saved_once_everything_found_is_decided(self):
        group = self.anonymized()
        self.api.interview_export()
        target = Path(self.temporary.name, "out", "saved.txt")
        target.parent.mkdir()
        window = self.saving_to(target)
        refused = self.api.interview_save_text()
        self.assertEqual((refused["ok"], window.asked), (False, None))
        self.assertIn("непроверенных", refused["error"])

        masked = self.api.interview_mask(0, group["key"])
        self.api.interview_set_topic(masked["revision"], 2, "Имя")
        saved = self.api.interview_save_text()
        self.assertTrue(saved["ok"], saved)
        self.assertEqual(window.asked["save_filename"], "Интервью 1-anonymized.txt")
        self.assertEqual(window.asked["directory"], str(self.home))
        self.assertEqual(
            target.read_text(encoding="utf-8"),
            "Интервью 1\n\nСобеседник 1: Как вас зовут?\n\n[00:00:10] Имя\n\nСобеседник 2: Меня зовут Персона 1.\n",
        )
        self.assertEqual((saved["export"]["saved"]["file"], saved["export"]["saved"]["current"]), ("saved.txt", True))
        self.assertTrue(self.api.study_view()["study"]["interviews"][0]["exported"])
        # The interview changes: what was saved is of an earlier one.
        self.api.interview_retext(masked["revision"] + 1, 1, "Как вас звать?")
        self.assertFalse(self.api.interview_export()["export"]["saved"]["current"])
        self.assertFalse(self.api.study_view()["study"]["interviews"][0]["exported"])
        # A dialog that is closed saves nothing.
        self.saving_to(None)
        self.assertTrue(self.api.interview_save_text()["cancelled"])

    def test_an_interview_made_by_mistake_is_deleted_and_leaves_nothing(self):
        self.transcribed((1, "Да."))
        self.session.enter(Unlocked(self.study))
        deleted = self.api.delete_interview(self.key())
        self.assertTrue(deleted["ok"], deleted)
        self.assertEqual(self.interview_files(), [])
        # Its recording is a recording without work again.
        [entry] = deleted["study"]["interviews"]
        self.assertEqual((entry["name"], entry["project"], entry["paths"]), ("интервью", "", [str(self.media)]))
        self.assertFalse(self.api.delete_interview(entry["key"])["ok"])  # the program deletes no bare recording

    def test_forgetting_an_exported_interview_leaves_a_line_under_its_name_for_export(self):
        group = self.anonymized()
        self.api.interview_export()
        self.api.interview_mask(0, group["key"])
        self.saving_to(Path(self.temporary.name, "Интервью 1-anonymized.txt"))
        self.assertTrue(self.api.interview_save_text()["ok"])

        # The open interview, with its recording.
        forgotten = self.api.delete_interview(self.key("Анна"), True)
        self.assertTrue(forgotten["ok"], forgotten)
        self.assertEqual(forgotten["session"]["state"], "unlocked")
        self.assertEqual(
            sorted(item.name for item in Path(self.temporary.name).iterdir() if not item.name.startswith(".")),
            ["Интервью 1-anonymized.txt"],
        )
        [line] = forgotten["study"]["interviews"]
        self.assertEqual((line["name"], line["project"], line["paths"]), ("Интервью 1-anonymized.txt", "", []))
        self.assertTrue(line["forgotten_at"] >= line["exported_at"] > 0)
        # Nothing of it opens, and the line is not deleted.
        self.assertFalse(self.api.open_interview(line["key"])["ok"])
        self.assertFalse(self.api.delete_interview(line["key"])["ok"])

    def test_the_window_decides_on_a_group_of_the_key(self):
        self.transcribed((1, "Как вас зовут?"), (2, "Меня зовут Анна."))
        [group] = self.api.interview_anonymization()["anonymization"]["groups"]
        self.assertEqual((group["name"], group["decision"]), ("Анна", None))
        masked = self.api.interview_mask(0, group["key"])
        self.assertTrue(masked["ok"], masked)
        self.assertEqual(masked["anonymization"]["groups"][0]["occurrences"][0]["shown"], "Персона 1.")
        thrown = self.api.interview_dismiss(masked["revision"], [group["occurrences"][0]["span"]], "personal_data")
        self.assertEqual(thrown["anonymization"]["groups"], [])
        back = self.api.interview_restore(thrown["revision"], thrown["anonymization"]["dismissed"][0]["spans"])
        self.assertEqual(back["anonymization"]["groups"][0]["decision"], None)

    def test_edits_from_the_window_are_saved_as_they_are_made(self):
        self.assertFalse(self.api.interview_retext(0, 1, "Да.")["ok"])  # nothing is open
        revision = self.transcribed((1, "Как вас зовут?"), (2, "Меня зовут Анна."))["transcript"]["revision"]

        typed = self.api.interview_retext(revision, 2, "Меня зовут Анна Петровна.")
        self.assertTrue(typed["ok"], typed)
        self.assertEqual([turn["id"] for turn in typed["changed"]], [2])
        split = self.api.interview_split(typed["revision"], 2, "Меня зовут ", "Анна Петровна.")
        self.assertEqual(split["order"], [1, 2, 3])
        given = self.api.interview_set_speaker(split["revision"], 3, "1")
        self.assertEqual(given["changed"][0]["speaker"], 1)
        self.assertTrue(self.api.interview_undo()["redo"])
        latest = self.api.interview_redo()["revision"]

        # The window still shows the first version: it gets the current one.
        stale = self.api.interview_merge(revision, 3)
        self.assertEqual((stale["ok"], stale["kind"], stale["revision"]), (False, "stale", latest))
        self.assertEqual(len(stale["changed"]), 3)
        # Turns by different speakers are not joined, and nothing changes.
        # The message that names turns by number goes to the log, and the
        # person is told in their language.
        with self.assertLogs("alumenans.operations.interview", "WARNING") as logged:
            refused = self.api.interview_merge(latest, 3)
        self.assertEqual((refused["ok"], refused["kind"]), (False, "refused"))
        self.assertEqual(refused["error"], i18n.t("edit.different_speakers"))
        self.assertIn("turns 2 and 3", logged.output[0])
        with self.assertLogs("alumenans.operations.interview", "WARNING"):
            self.assertEqual(self.api.interview_merge(latest, 99)["error"], i18n.t("edit.does_not_fit"))

        self.api.open_interview(self.key())
        self.assertEqual(
            self.texts(self.api.interview_view()),
            ["Как вас зовут?", "Меня зовут", "Анна Петровна."],
        )

    def test_a_flag_suggests_another_wording_from_the_table_of_the_speech_model(self):
        result = transcription((1, "Где вы были?"), (2, "Я ходила в мгазин, потом домой."))
        result["turns"][1]["words"][3]["confidence"] = 0.6
        # The table of the recording, as the transcriber sends it. At the
        # misheard word, which begins after 13 seconds, the model gave the
        # right word half the probability of the one that it wrote.
        rows = np.full((500, 3), -20.0, dtype=np.float32)
        rows[:, 0] = 0.0
        rows[13 * 25] = np.log([0.1, 0.6, 0.3])
        result["table"] = SpeechTable.of(
            [rows], model="a-speech-model", pieces=("<blk>", " мгазин", " магазин"), blank=0, frame_seconds=0.04
        ).as_json()
        self.transcriber.result = json.loads(json.dumps(result))
        self.api.transcribe(2)
        settled(self.session)

        (flag,) = self.api.interview_check()["flags"]
        self.assertEqual((flag["text"], flag["suggestions"]), ("мгазин", ["магазин"]))

        # The table is in the interview file: the suggestion is there
        # again when the interview is opened again.
        self.api.open_interview(self.key())
        (flag,) = self.api.interview_check()["flags"]
        self.assertEqual(flag["suggestions"], ["магазин"])

    def test_the_checks_run_on_the_transcript_the_application_holds(self):
        self.assertFalse(self.api.interview_check()["ok"])  # nothing is open
        result = transcription((1, "Где вы были?"), (2, "Я ходила в магазин, потом домой."))
        result["turns"][1]["words"][3].update(text="мгазин,", confidence=0.2)
        self.transcriber.result = result
        self.api.transcribe(2)
        settled(self.session)

        found = self.api.interview_check()
        self.assertTrue(found["ok"], found)
        self.assertEqual(found["revision"], 0)
        self.assertEqual(found["flags"], [{
            "id": "flag-7-7", "span": [7, 7], "text": "мгазин", "score": 0.8,
            "reasons": ["lexicon", "speech_model"], "suggestions": [],
        }])

        # A flag the person dismissed stays away, also after a reopening.
        kept = self.api.interview_dismiss(0, [[7, 7]], "proofreading")
        self.assertEqual((kept["ok"], kept["revision"], kept["changed"]), (True, 1, []))
        self.assertEqual(self.api.interview_check()["flags"], [])
        self.api.open_interview(self.key())
        self.assertEqual(self.api.interview_check()["flags"], [])

        replaced = self.api.interview_retext(1, 2, "Я ходила в универмаг, потом домой.")
        self.assertTrue(replaced["ok"], replaced)
        after = self.api.interview_check()
        self.assertEqual((after["revision"], after["flags"]), (2, []))

    def test_a_word_the_study_remembers_is_no_longer_flagged_in_any_form(self):
        self.transcribed((1, "Она задонатила фонду."))

        flags = self.api.interview_check()["flags"]
        self.assertEqual([(flag["reasons"], flag["text"]) for flag in flags], [(["lexicon"], "задонатила")])
        self.assertTrue(self.api.study_add_word("задонатить")["ok"])
        self.assertEqual(self.api.interview_check()["flags"], [])
        self.assertTrue(self.api.study_remove_word("задонатить")["ok"])
        self.assertEqual(len(self.api.interview_check()["flags"]), 1)

    def test_choosing_another_recording_closes_the_interview(self):
        self.transcribed((1, "Как вас зовут?"))
        other = Path(self.temporary.name, "другое.m4a")
        other.touch()

        self.assertTrue(self.api.open_interview(self.key(other.stem))["ok"])

        self.assertIsInstance(self.session.state, Chosen)
        self.assertFalse(self.api.interview_set_stage("export")["ok"])

    def test_the_window_is_told_the_session_again_only_when_it_moved(self):
        told = self.api.progress(-1)
        self.assertEqual((told["session"]["state"], told["session"]["recording"]["key"]), ("chosen", str(self.media)))
        self.assertIsNone(told["job"])
        self.assertNotIn("session", self.api.progress(told["session"]["version"]))
        self.session.enter(Unlocked(self.study))
        self.assertEqual(self.api.progress(told["session"]["version"])["session"]["state"], "unlocked")

    def test_rejects_invalid_speaker_count(self):
        response = self.api.transcribe(12)

        self.assertFalse(response["ok"])
        self.assertIsNone(self.transcriber.started)
        self.assertIsInstance(self.session.state, Chosen)


# A fast key derivation: the real one takes a noticeable fraction of a second.
@patch("alumenans.storage.cipher.KDF_ITERATIONS", 10)
class StudyLockTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.folder = Path(self.temporary.name, "study")
        self.folder.mkdir()
        self.media = self.folder / "интервью.m4a"
        self.media.touch()
        self.api = AppApi(Window())
        self.session = self.api._session
        # Opening a study remembers it; never in the real install folder.
        self.last_folder = Path(self.temporary.name, ".last-folder")
        self.enterContext(patch("alumenans.operations.study.LAST_FOLDER", self.last_folder))
        # Opening a study downloads the models of its language that are
        # missing; never here. `self.missing` says which are missing, and
        # `self.downloader` makes the job that stands in for the download.
        self.missing = self.enterContext(patch("alumenans.models.missing", return_value=[]))
        self.downloader = self.enterContext(patch("alumenans.operations.study._downloader"))

    def tearDown(self):
        self.session.close()
        self.temporary.cleanup()

    def unlocked(self, reply, api=None):
        """Whether the password was taken and the study is open once its models are there."""

        session = (api or self.api)._session
        return reply["ok"] and isinstance(settled(session), Unlocked)

    def test_without_a_study_nothing_about_a_recording_works(self):
        for reply in (
            self.api.choose_recording(),
            self.api.transcribe(2),
            self.api.open_interview("x"),
            self.api.study_add_word("отписка"),
        ):
            with self.subTest(reply=reply):
                self.assertFalse(reply["ok"])
        self.assertEqual(list(self.folder.iterdir()), [self.media])

    def test_a_chosen_folder_is_locked_and_nothing_is_written(self):
        reply = self.api.study_open(str(self.folder))

        self.assertTrue(reply["ok"])
        told = reply["session"]
        self.assertEqual((told["state"], told["folder"], told["exists"]), ("locked", str(self.folder), False))
        self.assertEqual(told["languages"], ["en", "ru"])
        self.assertFalse(self.api.open_interview("x")["ok"])
        self.assertEqual(list(self.folder.iterdir()), [self.media])

    def test_the_models_of_the_language_are_fetched_before_any_interview_is_read(self):
        self.api.study_open(str(self.folder))
        with patch.object(OpenStudy, "look", side_effect=AssertionError("read too early")):
            self.missing.return_value = ["a model"]
            self.downloader.return_value = FakeJob(Ended("failed", error="No internet."))
            created = self.api.study_create("правильный пароль", "ru")
            # The password was taken, and the window is told the models are coming.
            self.assertEqual((created["ok"], created["session"]["state"]), (True, "preparing"))
            # Not opened, and locked again: nothing is half-unlocked.
            self.assertEqual(settled(self.session), Locked(self.folder, "No internet."))
        self.assertEqual(self.api.progress(-1)["session"]["problem"], "No internet.")
        self.assertEqual(self.downloader.call_args.args[0].code, "ru")
        self.missing.return_value = []
        self.assertTrue(self.unlocked(self.api.study_unlock("правильный пароль")))

    def test_while_the_models_come_the_study_is_not_open_yet(self):
        during = []
        # Missing when the study is unlocked, and there when the download is over.
        self.missing.side_effect = [["a model"], []]
        self.downloader.return_value = FakeJob(Ended("done"), before=lambda: during.append(self.api.progress(-1)))
        self.api.study_open(str(self.folder))
        self.assertTrue(self.unlocked(self.api.study_create("правильный пароль", "ru")))

        [heard] = during
        told = heard["session"]
        self.assertEqual((told["state"], told["folder"]), ("preparing", str(self.folder)))
        self.assertNotIn("study", told)
        self.assertEqual(heard["job"], {"message": "Working", "fraction": 0.25, "started_at": 1.0})
        self.missing.side_effect = None
        self.assertEqual(self.api.study_view()["study"]["interviews"][0]["name"], self.media.stem)

    def test_a_study_whose_models_are_there_is_unlocked_at_once(self):
        self.api.study_open(str(self.folder))

        created = self.api.study_create("правильный пароль", "ru")

        self.assertEqual(created["session"]["state"], "unlocked")
        self.downloader.assert_not_called()

    def test_a_download_that_the_user_stops_locks_the_study_again_without_a_problem(self):
        self.missing.return_value = ["a model"]
        job = self.downloader.return_value = FakeJob(Ended("done"), held=True)
        self.api.study_open(str(self.folder))
        self.assertEqual(self.api.study_create("правильный пароль", "ru")["session"]["state"], "preparing")

        self.assertTrue(self.api.stop_job()["ok"])

        self.assertEqual(settled(self.session), Locked(self.folder))
        self.assertTrue(job.closed)

    def test_a_download_that_ends_with_a_model_still_missing_is_a_failure(self):
        self.missing.return_value = ["a model"]
        self.downloader.return_value = FakeJob(Ended("done"))
        self.api.study_open(str(self.folder))
        self.api.study_create("правильный пароль", "ru")

        self.assertEqual(settled(self.session), Locked(self.folder, i18n.t("models.failed")))

    def test_closing_the_session_stops_the_download(self):
        self.missing.return_value = ["a model"]
        job = self.downloader.return_value = FakeJob(Ended("done"), held=True)
        self.api.study_open(str(self.folder))
        self.api.study_create("правильный пароль", "ru")

        self.session.close()

        self.assertTrue(job.closed)

    def test_create_then_unlock(self):
        self.api.study_open(str(self.folder))
        self.assertTrue(self.unlocked(self.api.study_create("правильный пароль", "ru")))
        self.assertTrue(OpenStudy.exists(self.folder))
        [entry] = self.api.study_view()["study"]["interviews"]
        self.assertEqual(self.api.open_interview(entry["key"])["session"]["state"], "chosen")

        reopened = AppApi(Window())
        try:
            self.assertTrue(reopened.study_open(str(self.folder))["session"]["exists"])
            wrong = reopened.study_unlock("не тот пароль")
            self.assertEqual((wrong["ok"], wrong["kind"]), (False, "wrong_password"))
            self.assertFalse(reopened.open_interview(entry["key"])["ok"])

            self.assertTrue(self.unlocked(reopened.study_unlock("правильный пароль"), reopened))
            self.assertTrue(reopened.open_interview(entry["key"])["ok"])
        finally:
            reopened._session.close()

    def test_a_new_study_is_in_the_language_it_was_created_with(self):
        self.api.study_open(str(self.folder))
        with self.assertLogs("alumenans.session", "ERROR"):
            self.assertFalse(self.api.study_create("правильный пароль", "xx")["ok"])
        self.assertFalse(OpenStudy.exists(self.folder))
        self.assertTrue(self.unlocked(self.api.study_create("правильный пароль", "en")))
        self.assertEqual(self.session.state.study.language.code, "en")
        # And stays in it: the language is read from the study file.
        self.api.study_open(str(self.folder))
        self.assertTrue(self.unlocked(self.api.study_unlock("правильный пароль")))
        self.assertEqual(self.session.state.study.language.code, "en")

    def test_short_password_and_second_create_are_refused(self):
        self.api.study_open(str(self.folder))
        self.assertFalse(self.api.study_create("кратко", "ru")["ok"])
        self.assertFalse(OpenStudy.exists(self.folder))
        self.assertTrue(self.unlocked(self.api.study_create("достаточно длинный", "ru")))
        self.assertFalse(self.api.study_create("достаточно длинный", "ru")["ok"])

    def test_choosing_another_folder_locks_again(self):
        self.api.study_open(str(self.folder))
        self.assertTrue(self.unlocked(self.api.study_create("правильный пароль", "ru")))
        [entry] = self.api.study_view()["study"]["interviews"]
        self.api.open_interview(entry["key"])
        other = Path(self.temporary.name, "other")
        other.mkdir()

        self.api.study_open(str(other))

        self.assertEqual(self.session.state, Locked(other))
        self.assertIsNone(self.session.recording())
        self.assertFalse(self.api.transcribe(2)["ok"])

    def test_no_other_folder_is_chosen_while_a_recording_is_transcribed(self):
        self.api.study_open(str(self.folder))
        self.assertTrue(self.unlocked(self.api.study_create("правильный пароль", "ru")))
        study = self.session.state.study
        self.session.enter(Transcribing(study, Recording.of([self.media]), FakeJob(Ended("stopped"))))

        refused = self.api.study_open(str(self.folder))

        self.assertEqual((refused["ok"], refused["kind"]), (False, "refused"))
        self.assertIn("расшифровк", refused["error"])
        self.assertIsInstance(self.session.state, Transcribing)

    def test_the_last_study_is_offered_only_while_it_exists(self):
        self.assertEqual(self.api.last_study_folder()["folder"], "")

        self.api.study_open(str(self.folder))
        self.assertTrue(self.unlocked(self.api.study_create("правильный пароль", "ru")))

        offered = self.api.last_study_folder()
        self.assertEqual(offered["folder"], str(self.folder))
        self.assertEqual(offered["name"], "study")
        # A remembered folder that no longer holds a study isn't offered.
        self.last_folder.write_text(self.temporary.name, encoding="utf-8")
        self.assertEqual(self.api.last_study_folder()["folder"], "")


if __name__ == "__main__":
    unittest.main()
