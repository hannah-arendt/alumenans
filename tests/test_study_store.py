"""The study file: what the interviews of a study share."""

import os
from contextlib import closing
import tempfile
import unittest
from pathlib import Path

from alumenans import i18n
from alumenans.storage import cipher
from alumenans.storage.cipher import StudySecret
from alumenans.storage.study_store import SCHEMA_VERSION, STUDY_FILE_NAME, StudyError, StudyStore
from tests.old_schemas import STUDY_3


def setUpModule():
    i18n.set_language("en", persist=False)


class StudyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / STUDY_FILE_NAME
        self.secret = StudySecret(os.urandom(16), os.urandom(32))

    def test_a_study_keeps_the_language_it_was_created_in(self):
        with closing(StudyStore(self.path, self.secret)) as store:
            with self.assertRaises(ValueError):
                store.ensure_study()
            study = store.ensure_study("ru")
        with closing(StudyStore(self.path, self.secret)) as store:
            self.assertEqual(store.ensure_study("en"), study)
            self.assertEqual(store.load_study()["language"], "ru")

    def test_a_file_of_a_schema_nobody_can_convert_is_refused(self):
        for version in ("2", str(SCHEMA_VERSION + 1)):
            with self.subTest(version=version):
                self.path.unlink(missing_ok=True)
                other = cipher.connect(self.path, self.secret)
                other.executescript(
                    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                    f"INSERT INTO meta VALUES ('schema', '{version}');"
                )
                other.close()
                with self.assertRaisesRegex(StudyError, "another version"):
                    StudyStore(self.path, self.secret).connect()

    def test_a_file_of_schema_3_opens_with_its_title_and_words(self):
        old = cipher.connect(self.path, self.secret)
        old.executescript(STUDY_3)
        old.executescript(
            """
            INSERT INTO meta VALUES ('schema', '3');
            INSERT INTO study VALUES ('abc', 'ru', 'Volunteers', 'A guide.', 'A programme.', 'Notes.', 1.0, 2.0);
            INSERT INTO study_words VALUES ('abc', 'crowdfunding', 'proofreading', 3.0);
            INSERT INTO study_version VALUES ('abc', '2', '2026-01-01', 'AB', 'inbox', 4.0);
            INSERT INTO documents VALUES ('d1', 'abc', '', 'vocabulary', 'names', 'names.txt', 'Pacman', 5.0);
            """
        )
        old.close()
        with closing(StudyStore(self.path, self.secret)) as store:
            self.assertEqual(store.ensure_study(), "abc")
            self.assertEqual(
                store.load_study(), {"id": "abc", "language": "ru", "title": "Volunteers", "updated_at": 2.0}
            )
            self.assertEqual(store.words(), ["crowdfunding"])
            self.assertEqual(store.forgotten(), [])
            tables = {tuple(row) for row in store.connect().execute("SELECT name, group_concat(column) FROM (SELECT m.name AS name, p.name AS column FROM sqlite_master m, pragma_table_info(m.name) p WHERE m.type = 'table' ORDER BY m.name, p.cid) GROUP BY name")}
        with closing(StudyStore(self.path.with_name("fresh"), self.secret)) as fresh:
            self.assertEqual(
                tables,
                {tuple(row) for row in fresh.connect().execute("SELECT name, group_concat(column) FROM (SELECT m.name AS name, p.name AS column FROM sqlite_master m, pragma_table_info(m.name) p WHERE m.type = 'table' ORDER BY m.name, p.cid) GROUP BY name")},
            )

    def test_the_title_can_be_changed(self):
        with closing(StudyStore(self.path, self.secret)) as store:
            store.ensure_study("ru")
            self.assertEqual(store.load_study()["title"], "")
            store.set_title("Volunteers")
        with closing(StudyStore(self.path, self.secret)) as store:
            self.assertEqual(store.load_study()["title"], "Volunteers")

    def test_the_words_the_person_asked_to_remember(self):
        with closing(StudyStore(self.path, self.secret)) as store:
            store.ensure_study("ru")
            store.add_word(" отписка ")
            store.add_word("задонатить")
            store.add_word("задонатить")
            self.assertEqual(store.words(), ["задонатить", "отписка"])
            store.remove_word("отписка")
            self.assertEqual(store.words(), ["задонатить"])
            with self.assertRaises(StudyError):
                store.add_word(" ")

    def test_an_interview_that_was_saved_and_deleted_leaves_a_line(self):
        with closing(StudyStore(self.path, self.secret)) as store:
            store.ensure_study("ru")
            store.add_forgotten("Interview 3", 100.0)
        with closing(StudyStore(self.path, self.secret)) as store:
            [line] = store.forgotten()
            self.assertEqual((line["name"], line["exported_at"]), ("Interview 3", 100.0))
            self.assertGreater(line["forgotten_at"], 100.0)


if __name__ == "__main__":
    unittest.main()
