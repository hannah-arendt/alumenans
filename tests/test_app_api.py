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

from alumenans.api import AppApi
from alumenans.launch import (
    is_incomplete_build,
    missing_packages,
    prepare_launch,
)
from alumenans.dependencies import required_modules
from alumenans.paths import PACKAGE_DIR
from alumenans import i18n, languages
from alumenans.operations.study import listed, study_payload
from alumenans.session import Chosen, Locked, Open, Preparing, Recording, Study, Transcribing, Unlocked
from alumenans.storage.cipher import StudySecret
from alumenans.storage.study_store import study_path_for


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
        "source_name": "интервью.m4a",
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


class FakeTranscriber:
    """Ends a transcription the moment it is started, as the manager would
    on its own thread: with `result`, or as `outcome` says."""

    def __init__(self):
        self.started = None
        self.result = None
        self.outcome = "done"

    def status(self):
        return {"status": "idle", "result": self.result}

    def reset(self):
        return {"ok": True}

    def start(self, paths, language, speaker_count, finished):
        self.started = (paths, speaker_count)
        error = "The worker stopped." if self.outcome == "error" else None
        threading.Thread(target=finished, args=(self.outcome, self.result, error), daemon=True).start()
        return {"ok": True}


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
        self.media = Path(self.temporary.name, "интервью.m4a")
        self.media.touch()
        self.transcriber = FakeTranscriber()
        self.api = AppApi(self.transcriber)
        self.session = self.api._session
        # Listing a study remembers its folder; never in the real install folder.
        self.enterContext(patch("alumenans.operations.study.LAST_FOLDER", Path(self.temporary.name, ".last-folder")))
        # An unlocked study with a recording chosen: a state is a value.
        self.study = Study.open(Path(self.temporary.name), StudySecret(os.urandom(16), os.urandom(32)), "ru")
        listed(self.study)
        self.session.enter(Chosen(self.study, Recording.of([self.media])))

    def tearDown(self):
        self.session.close()
        self.temporary.cleanup()

    def interview_files(self):
        return [item.name for item in Path(self.temporary.name).glob("*.interview.alumenans")]

    def transcribed(self, *turns, guide="", notes=""):
        """Transcribes the chosen recording into these turns, and returns the interview that opens."""

        self.transcriber.result = transcription(*turns)
        self.assertTrue(self.api.transcribe(2, guide, notes)["ok"])
        self.assertIsInstance(settled(self.session), Open)
        return self.api.interview_view()

    def key(self, name=None):
        """The key, in the study's list, of the interview of a recording."""

        [entry] = [item for item in self.study.listing["recordings"] if item["name"] == (name or self.media.name)]
        return entry["key"]

    def texts(self, state):
        return [
            " ".join(word["text"] for word in turn["words"])
            for turn in state["transcript"]["changed"]
        ]

    def test_transcription_needs_an_unlocked_study(self):
        self.session.enter(Locked(Path(self.temporary.name)))

        response = self.api.transcribe(2)

        self.assertFalse(response["ok"])
        self.assertIn("паролем", response["error"])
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
        self.assertTrue(call(self.api.transcribe, 2, "Guide.", "Notes.")["ok"])
        settled(self.session)
        created = call(self.api.interview_view)

        # The fresh transcription is shown as the speech model wrote it.
        self.assertEqual(self.texts(created), ["Как вас зовут ?", "Меня зовут Анна.."])
        self.assertEqual((created["guide"], created["notes"]), ("Guide.", "Notes."))
        self.assertEqual(len(self.interview_files()), 1)
        self.assertEqual(call(self.api.interview_save_context, "Another guide.", "")["ok"], True)
        marked = call(self.api.interview_set_topic, 0, 2, "Name")
        self.assertEqual((marked["ok"], marked["topics"]), (True, [(2, "Name")]))
        self.assertEqual(call(self.api.interview_remove_topic, 0, 2)["kind"], "stale")
        # Opened again from the study's list, it is as it was left.
        self.assertEqual(call(self.api.open_interview, self.key())["session"]["state"], "open")
        loaded = call(self.api.interview_view)
        self.assertEqual(
            {key: value for key, value in loaded.items() if key not in ("transcript", "ok")},
            {
                "recording": "интервью.m4a",
                "duration": 20.0,
                "guide": "Another guide.",
                "notes": "",
            },
        )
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
        self.assertFalse(self.api.interview_save_context("Guide.", "")["ok"])
        self.assertEqual(self.interview_files(), [])
        self.assertFalse(self.api.open_interview("no such interview")["ok"])

    def test_the_work_opens_without_its_recording(self):
        self.transcribed((1, "Как вас зовут?"))
        key = self.key()
        self.media.unlink()
        listed(self.study)

        opened = self.api.open_interview(key)

        self.assertTrue(opened["ok"], opened)
        self.assertNotIn("recording", opened["session"])
        self.assertEqual(self.texts(self.api.interview_view()), ["Как вас зовут?"])
        self.assertIsNone(self.session.recording())

    def test_a_recording_outside_the_study_folder_is_found_again(self):
        elsewhere = tempfile.TemporaryDirectory()
        self.addCleanup(elsewhere.cleanup)
        outside = Path(elsewhere.name, "снаружи.m4a")
        outside.touch()
        self.session.enter(Chosen(self.study, Recording.of([outside])))
        self.transcriber.result = {**transcription((1, "Да.")), "source_name": outside.name}
        self.api.transcribe(2)
        settled(self.session)
        self.session.enter(Unlocked(self.study))

        # The interview knows where its recording was, and the list offers it with it.
        entry = next(item for item in self.study.listing["recordings"] if item["name"] == outside.name)
        self.assertEqual((entry["audio"], entry["paths"]), (True, [str(outside)]))
        self.assertIn("recording", self.api.open_interview(entry["key"])["session"])
        self.assertEqual(self.session.recording().first.name, outside.name)

        # A recording that is gone from there is no recording: the work opens without it.
        self.session.enter(Unlocked(self.study))
        outside.unlink()
        listed(self.study)
        self.assertNotIn("recording", self.api.open_interview(entry["key"])["session"])

    def test_an_interview_in_another_language_than_the_study_is_not_opened(self):
        self.transcribed((1, "Как вас зовут?"))
        key = self.key()
        self.session.enter(Unlocked(self.study))
        with patch.object(self.study, "language", languages.Language("en", {})):
            with self.assertLogs("alumenans.session", "ERROR"):
                opened = self.api.open_interview(key)
            listed = study_payload(self.study)
        self.assertFalse(opened["ok"])
        self.assertIn("другом языке", opened["error"])
        self.assertEqual(len(listed["problems"]), 1)
        self.assertIsInstance(self.session.state, Unlocked)

    def test_transcribing_again_replaces_the_work(self):
        self.transcribed((1, "Как вас зовут?"), (2, "Анна."))
        self.assertTrue(self.api.interview_retext(0, 2, "Анна Петровна.")["ok"])

        self.transcriber.result = transcription((1, "Как вас зовут? Анна."))
        self.assertEqual(self.api.transcribe(1)["kind"], "refused")  # not by the way: it is asked for by name
        self.assertTrue(self.api.transcribe_again(1)["ok"])
        self.assertIsInstance(settled(self.session), Open)

        self.assertEqual(self.texts(self.api.interview_view()), ["Как вас зовут? Анна."])
        self.assertEqual(len(self.interview_files()), 1)

    def test_only_a_fully_anonymized_interview_is_exported(self):
        self.enterContext(patch("alumenans.models.Model.ready", return_value=False))
        self.transcribed((1, "Как вас зовут?"), (2, "Меня зовут Анна."), notes="Notes.")
        # The name was found and nothing is decided about it.
        self.assertIn("1", self.api.export_interview()["error"])
        self.assertIn("1", self.api.save_anonymized_text()["error"])

        view = self.api.interview_anonymization()["anonymization"]
        [suggestion] = view["suggestions"]
        accepted = self.api.interview_accept(
            0, suggestion["spans"], suggestion["entity"], suggestion["category"], suggestion["pseudonym"]
        )
        self.assertTrue(accepted["ok"], accepted)
        self.assertEqual(accepted["anonymization"]["open"], [])
        exported = self.api.export_interview()
        self.assertTrue(exported["ok"], exported)
        export = json.loads(Path(exported["path"]).read_text(encoding="utf-8"))
        self.assertEqual(
            export["turns"][1],
            {
                "id": "2",
                "ordinal": 1,
                "speaker": 2,
                "start": 10.0,
                "end": 12.8,
                "text": "Меня зовут Персона 1.",
            },
        )
        self.assertEqual(export["notes"], "Notes.")
        self.assertNotIn("Анна", Path(exported["path"]).read_text(encoding="utf-8"))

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
        self.assertTrue(self.api.interview_undo()["can_redo"])
        latest = self.api.interview_redo()["revision"]

        # The window still shows the first version: it gets the current one.
        stale = self.api.interview_merge(revision, 3)
        self.assertEqual((stale["ok"], stale["kind"], stale["revision"]), (False, "stale", latest))
        self.assertEqual(len(stale["changed"]), 3)
        # Turns by different speakers are not joined, and nothing changes.
        with self.assertLogs("alumenans.session", "WARNING"):
            refused = self.api.interview_merge(latest, 3)
        self.assertEqual((refused["ok"], refused["kind"]), (False, "refused"))

        self.api.open_interview(self.key())
        self.assertEqual(
            self.texts(self.api.interview_view()),
            ["Как вас зовут?", "Меня зовут", "Анна Петровна."],
        )

    def test_the_checks_run_on_the_transcript_the_application_holds(self):
        self.assertFalse(self.api.interview_check()["ok"])  # nothing is open
        result = transcription((1, "Где вы были?"), (2, "Я ходила в магазин, потом домой."))
        result["turns"][1]["words"][3].update(text="мгазин,", confidence=0.2)
        self.transcriber.result = result
        self.api.transcribe(2)
        settled(self.session)

        found = self.api.interview_check("Guide.", "Notes.")
        self.assertTrue(found["ok"], found)
        self.assertEqual(found["revision"], 0)
        self.assertEqual(found["flags"], [{
            "id": "flag-7-7", "span": [7, 7], "text": "мгазин", "score": 0.8,
            "reasons": ["lexicon", "speech_model"], "suggestion": None,
        }])
        self.assertEqual(
            self.api.known_words(["Морем", "мгазин"]),
            {"ok": True, "known": {"Морем": True, "мгазин": False}},
        )
        # The guide and notes the check used are the ones that are saved.
        self.assertEqual(self.api.interview_view()["guide"], "Guide.")

        # A flag the person dismissed stays away, also after a reopening.
        kept = self.api.interview_dismiss(0, [[7, 7]], "proofreading")
        self.assertEqual((kept["ok"], kept["revision"], kept["changed"]), (True, 1, []))
        self.assertEqual(self.api.interview_check("Guide.", "Notes.")["flags"], [])
        self.api.open_interview(self.key())
        self.assertEqual(self.api.interview_check("Guide.", "Notes.")["flags"], [])

        replaced = self.api.interview_replace(1, [[[7, 7], "универмаг,"]])
        self.assertTrue(replaced["ok"], replaced)
        after = self.api.interview_check("Guide.", "Notes.")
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
        listed(self.study)

        self.assertTrue(self.api.open_interview(self.key(other.name))["ok"])

        self.assertIsInstance(self.session.state, Chosen)
        self.assertFalse(self.api.interview_save_context("Guide.", "")["ok"])

    def test_the_window_is_told_the_session_again_only_when_it_moved(self):
        told = self.api.progress(-1)
        self.assertEqual((told["session"]["state"], told["session"]["recording"]["name"]), ("chosen", self.media.name))
        self.assertEqual(told["transcription"], {"status": "idle"})
        self.assertNotIn("session", self.api.progress(told["session"]["version"]))
        self.session.enter(Unlocked(self.study))
        self.assertEqual(self.api.progress(told["session"]["version"])["session"]["state"], "unlocked")

    def test_interface_is_shown_only_once_when_bridge_is_ready(self):
        shown = []
        ready = []

        class Window:
            @staticmethod
            def show():
                shown.append(True)

        api = AppApi(self.transcriber, ready_callback=lambda: ready.append(True))
        api._shell.window = Window()

        self.assertEqual(api.mark_interface_ready(), {"ok": True})
        self.assertEqual(api.mark_interface_ready(), {"ok": True})
        self.assertEqual(shown, [True])
        self.assertEqual(ready, [True])

    def test_rejects_invalid_speaker_count(self):
        response = self.api.transcribe(12)

        self.assertFalse(response["ok"])
        self.assertIsNone(self.transcriber.started)
        self.assertIsInstance(self.session.state, Chosen)


class BundledDependencyTests(unittest.TestCase):
    """Packages ship inside the build; the program only checks them.

    Previously, on a missing package or a version mismatch the program
    called pip — on first launch, needing internet, sometimes for half an
    hour. Now something missing means one thing: the build is damaged.
    Installing anything at launch is not allowed."""

    @staticmethod
    def present_except(*absent):
        return lambda module: None if module in absent else object()

    def test_a_missing_module_is_reported_by_name(self):
        with patch(
            "alumenans.dependencies.importlib.util.find_spec",
            side_effect=self.present_except("gliner", "onnx_asr"),
        ):
            self.assertEqual(missing_packages(), ["gliner", "onnx_asr"])

    def test_a_complete_build_needs_nothing(self):
        with patch(
            "alumenans.dependencies.importlib.util.find_spec",
            side_effect=self.present_except(),
        ):
            self.assertEqual(missing_packages(), [])

    def test_pyobjc_is_required_on_mac_only(self):
        self.assertIn("WebKit", required_modules("darwin"))
        self.assertNotIn("WebKit", required_modules("win32"))

    @patch("alumenans.launch.models.prepare", side_effect=AssertionError("no download is needed"))
    @patch("alumenans.launch.missing_packages", return_value=["torch"])
    def test_an_incomplete_build_stops_the_launch_at_once(self, _missing, _prepare):
        answer = prepare_launch()
        self.assertTrue(is_incomplete_build(answer), answer)

    @patch("alumenans.launch.stabilize_wallpaper")
    @patch("alumenans.launch._write_startup_log")
    @patch("alumenans.launch.missing_packages", return_value=[])
    def test_the_launch_stops_with_what_went_wrong_with_the_shared_models(self, _missing, _log, _wallpaper):
        # Moving an earlier version's files and downloading are both `prepare`'s.
        with patch("alumenans.launch.models.prepare", return_value="The file is in use.") as prepare:
            self.assertEqual(prepare_launch(), "The file is in use.")
            prepare.return_value = None
            self.assertIsNone(prepare_launch())

    def test_no_pip_is_left_in_the_program(self):
        source_text = "".join(
            (PACKAGE_DIR / name).read_text(encoding="utf-8")
            for name in ("app.py", "launch.py", "api.py")
        )
        self.assertNotIn('"-m", "pip"', source_text)
        self.assertNotIn("ALUMENANS_PACKAGES", source_text)

# A fast key derivation: the real one takes a noticeable fraction of a second.
@patch("alumenans.storage.cipher.KDF_ITERATIONS", 10)
class StudyLockTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.folder = Path(self.temporary.name, "study")
        self.folder.mkdir()
        self.media = self.folder / "интервью.m4a"
        self.media.touch()
        self.transcriber = FakeTranscriber()
        self.api = AppApi(self.transcriber)
        self.session = self.api._session
        # Opening a study remembers it; never in the real install folder.
        self.last_folder = Path(self.temporary.name, ".last-folder")
        self.enterContext(patch("alumenans.operations.study.LAST_FOLDER", self.last_folder))
        # Opening a study fetches the models of its language; never here.
        self.prepare = self.enterContext(patch("alumenans.models.prepare", return_value=None))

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
        with patch("alumenans.operations.study.study_interviews", side_effect=AssertionError("read too early")):
            self.prepare.return_value = "No internet."
            created = self.api.study_create("правильный пароль", "ru")
            # The password was taken, and the window is told the models are coming.
            self.assertEqual((created["ok"], created["session"]["state"]), (True, "preparing"))
            # Not opened, and locked again: nothing is half-unlocked.
            self.assertEqual(settled(self.session), Locked(self.folder, "No internet."))
        self.assertEqual(self.api.progress(-1)["session"]["problem"], "No internet.")
        self.assertEqual(self.prepare.call_args.args[0].code, "ru")
        self.prepare.return_value = None
        self.assertTrue(self.unlocked(self.api.study_unlock("правильный пароль")))

    def test_what_the_download_says_is_told_while_it_runs(self):
        said = []

        def prepare(language, progress):
            progress("Downloading the model")
            said.append(self.api.progress(-1))

        self.prepare.side_effect = prepare
        self.api.study_open(str(self.folder))
        self.assertTrue(self.unlocked(self.api.study_create("правильный пароль", "ru")))

        [during] = said
        self.assertEqual((during["download"], during["session"]["state"]), ("Downloading the model", "preparing"))
        # While the models come, the study is not open yet.
        self.assertNotIn("study", during["session"])
        after = self.api.progress(-1)
        self.assertEqual((after["download"], after["session"]["study"]["recordings"][0]["name"]), ("", self.media.name))

    def test_create_then_unlock(self):
        self.api.study_open(str(self.folder))
        self.assertTrue(self.unlocked(self.api.study_create("правильный пароль", "ru")))
        self.assertTrue(study_path_for(self.folder).is_file())
        [entry] = self.session.state.study.listing["recordings"]
        self.assertEqual(self.api.open_interview(entry["key"])["session"]["state"], "chosen")

        reopened = AppApi(FakeTranscriber())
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
        self.assertFalse(study_path_for(self.folder).exists())
        self.assertTrue(self.unlocked(self.api.study_create("правильный пароль", "en")))
        self.assertEqual(self.prepare.call_args.args[0].code, "en")
        # And stays in it: the language is read from the study file.
        self.api.study_open(str(self.folder))
        self.assertTrue(self.unlocked(self.api.study_unlock("правильный пароль")))
        self.assertEqual(self.prepare.call_args.args[0].code, "en")

    def test_short_password_and_second_create_are_refused(self):
        self.api.study_open(str(self.folder))
        self.assertFalse(self.api.study_create("кратко", "ru")["ok"])
        self.assertFalse(study_path_for(self.folder).exists())
        self.assertTrue(self.unlocked(self.api.study_create("достаточно длинный", "ru")))
        self.assertFalse(self.api.study_create("достаточно длинный", "ru")["ok"])

    def test_choosing_another_folder_locks_again(self):
        self.api.study_open(str(self.folder))
        self.assertTrue(self.unlocked(self.api.study_create("правильный пароль", "ru")))
        [entry] = self.session.state.study.listing["recordings"]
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
        self.session.enter(Transcribing(study, Recording.of([self.media]), "", ""))

        refused = self.api.study_open(str(self.folder))

        self.assertEqual((refused["ok"], refused["kind"]), (False, "refused"))
        self.assertIn("транскрибац", refused["error"])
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
