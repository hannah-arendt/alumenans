"""The study as it is on disk at one moment, and the questions it answers."""

import tempfile
import unittest
from pathlib import Path

from alumenans import i18n, languages
from alumenans.storage.study_store import StudyError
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


if __name__ == "__main__":
    unittest.main()
