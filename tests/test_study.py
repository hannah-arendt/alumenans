"""The study as it is on disk at one moment, and the questions it answers."""

import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from alumenans import i18n, languages
from alumenans.document.transcript import from_machine_turns
from alumenans.storage.cipher import StudySecret
from alumenans.storage.database import StorageError
from alumenans.storage.interview_store import Details, InterviewStore, summarize
from alumenans.storage.study_store import STUDY_FILE_NAME
from alumenans.study.open_study import OpenStudy
from alumenans.study.recording import Recording
from alumenans.study.study import (
    Export,
    Forgotten,
    Study,
    StudyError,
    Unstarted,
    Worked,
    interview_path_for,
    located,
    name_order,
    new_interview_path,
)


def setUpModule():
    i18n.set_language("en", persist=False)


def worked(name: str, *recording: str) -> Worked:
    files = tuple(Path("/study", file) for file in recording)
    return Worked(
        Path("/study", f"{name}.interview.alumenans"), name, tuple(map(str, files)), files, 10.0, "proofreading", Export()
    )


class StudyTests(unittest.TestCase):
    def setUp(self):
        self.anna = worked("Anna", "anna-1.m4a", "anna-2.m4a")
        self.boris = worked("Boris")
        self.unstarted = Unstarted(Path("/study/clara.m4a"))
        self.forgotten = Forgotten(3, "Interview 3-anonymized.txt", 1.0, 2.0)
        self.study = Study(
            Path("/study"),
            "Volunteers",
            languages.Language("xx", {}),
            (self.anna, self.boris, self.unstarted, self.forgotten),
        )

    def test_an_entry_is_found_by_its_key(self):
        for entry in self.study.entries:
            self.assertIs(self.study.entry(entry.key), entry)
        self.assertEqual(self.unstarted.name, "clara")
        with self.assertRaises(StudyError):
            self.study.entry("no such key")

    def test_only_an_interview_with_a_file_is_worked_on(self):
        self.assertIs(self.study.worked(self.anna.key), self.anna)
        for entry in (self.unstarted, self.forgotten):
            with self.assertRaises(StudyError):
                self.study.worked(entry.key)

    def test_a_file_is_the_recording_of_one_interview(self):
        second = Path("/study/anna-2.m4a")
        self.assertIs(self.study.owner([second]), self.anna)
        # The interview itself may be given its own file again.
        self.assertIsNone(self.study.owner([second], but=self.anna))
        self.assertIsNone(self.study.owner([Path("/study/clara.m4a")]))

    def test_an_interview_is_started_from_the_first_file_of_its_recording(self):
        self.assertIs(self.study.started_from(Path("/study/anna-1.m4a")), self.anna)
        self.assertIsNone(self.study.started_from(Path("/study/anna-2.m4a")))


class HelperTests(unittest.TestCase):
    def test_files_are_located_only_if_all_of_them_exist(self):
        with tempfile.TemporaryDirectory() as folder:
            first, second = Path(folder, "1.m4a"), Path(folder, "2.m4a")
            first.touch()
            self.assertEqual(located(str(file) for file in [first]), (first.resolve(),))
            self.assertEqual(located([first, second]), ())

    def test_a_number_in_a_name_is_sorted_by_its_value(self):
        names = ["Interview 10", "interview 2", "Anna"]
        self.assertEqual(sorted(names, key=name_order), ["Anna", "interview 2", "Interview 10"])

    def test_an_interview_file_is_named_after_the_recording_and_lives_in_the_study(self):
        self.assertEqual(
            interview_path_for("/audio/interview-3.mp3", "/study"),
            Path("/study/interview-3.interview.alumenans"),
        )

    def test_a_new_interview_gets_a_name_that_no_file_has(self):
        with tempfile.TemporaryDirectory() as folder:
            first = new_interview_path(Path(folder, "a.mp3"), folder)
            self.assertEqual(first.name, "a.interview.alumenans")
            first.touch()
            self.assertEqual(new_interview_path(Path(folder, "a.mp3"), folder).name, "a-2.interview.alumenans")

    def test_no_recording_name_turns_into_the_study_file(self):
        for recording in ("study.mp3", "Study.m4a", "STUDY.wav"):
            with self.subTest(recording=recording):
                path = interview_path_for(f"/audio/{recording}", "/study")
                self.assertNotEqual(path.name.casefold(), STUDY_FILE_NAME.casefold())


class OpenStudyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.secret = StudySecret(b"s" * 16, b"k" * 32)
        self.study = OpenStudy.new(self.folder, self.secret, "ru")
        self.addCleanup(self.study.close)

    def save(self, recording, secret=None, language="ru"):
        """Makes the interview file of a recording, behind the study's back."""

        machine = from_machine_turns([{"speaker": 1, "words": [{"text": "Hello.", "start": 0.0, "end": 0.5}]}])
        InterviewStore.create(
            interview_path_for(recording, self.folder),
            secret or self.secret,
            machine,
            Details(31.5, language, Path(recording).stem),
        ).close()

    def names(self, study):
        return [entry.name for entry in study.entries]

    # -- the list ------------------------------------------------------------

    def test_the_list_has_the_interviews_and_not_the_study_file(self):
        self.save("interview-1.mp3")
        study = self.study.look()
        self.assertEqual((self.names(study), study.unreadable), (["interview-1"], ()))
        # Reading the list leaves no "-wal" or "-shm" files beside an interview file.
        self.assertEqual(
            [item.name for item in self.folder.iterdir() if "interview" in item.name],
            ["interview-1.interview.alumenans"],
        )

    def test_files_that_cannot_be_read_are_reported_and_not_dropped(self):
        self.save("mine.mp3")
        self.save("theirs.mp3", StudySecret(b"t" * 16, b"k" * 32))
        self.save("english.mp3", language="en")
        plain = interview_path_for("old.mp3", self.folder)
        sqlite3.connect(plain).execute("CREATE TABLE t (x)").connection.close()
        study = self.study.look()
        self.assertEqual(self.names(study), ["mine"])
        self.assertEqual(len(study.unreadable), 3)
        for name in (plain.name, "theirs.interview.alumenans", "english.interview.alumenans"):
            [message] = [message for message in study.unreadable if name in message]
            # The message says more than the name of the file.
            self.assertRegex(message, r"could not be opened: \w")

    def test_a_damaged_file_is_reported_and_does_not_hide_the_others(self):
        self.save("mine.mp3")
        self.save("damaged.mp3")

        def damaged(path, secret):
            if path.name.startswith("damaged"):
                raise StorageError("database disk image is malformed")
            return summarize(path, secret)

        with patch("alumenans.study.open_study.summarize", damaged):
            study = self.study.look()
        self.assertEqual(self.names(study), ["mine"])
        [message] = study.unreadable
        self.assertIn("damaged.interview.alumenans", message)
        self.assertIn("database disk image is malformed", message)

    def test_a_file_that_was_deleted_meanwhile_is_left_out_and_not_made_again(self):
        self.save("gone.mp3")

        def deleted_first(path, secret):
            path.unlink()
            return summarize(path, secret)

        with patch("alumenans.study.open_study.summarize", deleted_first):
            study = self.study.look()
        self.assertEqual((study.entries, study.unreadable), ((), ()))
        self.assertEqual(list(self.folder.glob("gone*")), [])

    # -- transcribing again --------------------------------------------------

    def test_a_new_transcription_is_kept_when_the_file_of_the_old_interview_is_gone(self):
        media = self.folder / "anna-1.m4a"
        media.touch()
        recording = Recording.of([media])
        result = {"turns": [{"speaker": 1, "words": [{"text": "Hello.", "start": 0.0, "end": 0.5}]}], "duration": 1.0}
        self.study.create_interview(recording, result, "Anna", None).close()
        [entry] = self.study.look().entries
        # Deleted behind the study's back, while the recording was transcribed again.
        entry.file.unlink()
        again = self.study.create_interview(recording, result, "", entry)
        self.addCleanup(again.close)
        [made] = self.study.look().entries
        self.assertEqual((made.name, made.recording), ("Anna", (media.resolve(),)))
        self.assertEqual(again.value.transcript.turns[0].text, "Hello.")

    # -- the vocabulary ------------------------------------------------------

    def test_a_word_is_stored_with_single_spaces_and_a_bad_word_is_refused(self):
        self.assertEqual(self.study.add_word("  civil   society "), "civil society")
        self.assertEqual([entry.spellings[0] for entry in self.study.vocabulary().entries], ["civil society"])
        for word in (" ", "x" * 81):
            with self.assertRaises(StudyError):
                self.study.add_word(word)

    # -- the lock ------------------------------------------------------------

    def test_two_looks_do_not_read_the_folder_at_the_same_time(self):
        (self.folder / "anna.interview.alumenans").write_bytes(b"an interview")
        reading = []
        overlapped = []

        def slow(*arguments):
            overlapped.append(bool(reading))
            reading.append(True)
            time.sleep(0.05)
            reading.pop()
            raise StorageError("not an interview")

        with patch("alumenans.study.open_study.summarize", slow):
            looks = [threading.Thread(target=self.study.look) for _ in range(2)]
            for look in looks:
                look.start()
            for look in looks:
                look.join()
        self.assertEqual(overlapped, [False, False])

    def test_an_interview_whose_file_is_gone_is_refused_and_its_file_is_not_made_again(self):
        gone = Worked(self.folder / "anna.interview.alumenans", "Anna", (), (), 10.0, "proofreading", Export())
        for name, act in (
            ("open", lambda: self.study.open_interview(gone, None)),
            ("rename", lambda: self.study.rename_interview(gone, "Other")),
            ("attach", lambda: self.study.attach_recording(gone, [self.folder / "anna.m4a"])),
        ):
            with self.subTest(name):
                with self.assertRaises(StudyError):
                    act()
                self.assertFalse(gone.file.exists())

    def test_a_deletion_waits_for_a_look_that_is_under_way(self):
        file = self.folder / "anna.interview.alumenans"
        file.write_bytes(b"an interview")
        entry = Worked(file, "Anna", (), (), 10.0, "proofreading", Export())
        reading, read = threading.Event(), threading.Event()

        def slow(*arguments):
            reading.set()
            read.wait(5)
            raise StorageError("not an interview")

        with patch("alumenans.study.open_study.summarize", slow):
            look = threading.Thread(target=self.study.look)
            look.start()
            reading.wait(5)
            deletion = threading.Thread(target=self.study.delete_interview, args=(entry, False))
            deletion.start()
            deletion.join(0.1)
            self.assertTrue(file.exists())
            read.set()
            look.join()
            deletion.join()
        self.assertFalse(file.exists())


if __name__ == "__main__":
    unittest.main()
