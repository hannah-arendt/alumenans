"""The study as it is on disk at one moment, and the questions it answers."""

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from alumenans import i18n, languages
from alumenans.storage.cipher import StudySecret
from alumenans.storage.study_store import StudyError
from alumenans.study.open_study import OpenStudy
from alumenans.study.study import Export, Forgotten, Study, Unstarted, Worked, located, name_order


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


class OpenStudyTests(unittest.TestCase):
    """The lock of the handle serializes its methods."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.study = OpenStudy.open(self.folder, StudySecret(b"s" * 16, b"k" * 32), "ru")
        self.addCleanup(self.study.close)

    def test_two_looks_do_not_read_the_folder_at_the_same_time(self):
        reading = []
        overlapped = []

        def slow(*arguments):
            overlapped.append(bool(reading))
            reading.append(True)
            time.sleep(0.05)
            reading.pop()
            return [], []

        with patch("alumenans.study.open_study.summaries", slow):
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
            return [], []

        with patch("alumenans.study.open_study.summaries", slow):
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
