"""The study file: what the interviews of a study share."""

import os
from contextlib import closing
import tempfile
import unittest
from pathlib import Path

from alumenans import i18n
from alumenans.storage import cipher
from alumenans.storage.cipher import StudySecret
from alumenans.storage.database import StorageError
from alumenans.storage.study_store import SCHEMA_VERSION, STUDY_FILE_NAME, StudyStore
from tests.old_schemas import STUDY_3, STUDY_4

TABLES = (
    "SELECT name, group_concat(column) FROM (SELECT m.name AS name, p.name AS column"
    " FROM sqlite_master m, pragma_table_info(m.name) p WHERE m.type = 'table' ORDER BY m.name, p.cid)"
    " GROUP BY name"
)


def setUpModule():
    i18n.set_language("en", persist=False)


class StudyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / STUDY_FILE_NAME
        self.secret = StudySecret(os.urandom(16), os.urandom(32))

    def old_file(self, schema, rows):
        """Makes a study file as an earlier version of the app left it."""

        with closing(cipher.create(self.path, self.secret)) as old:
            old.executescript(schema)
            old.executescript(rows)

    def assert_tables_of_a_new_file(self, store):
        with closing(StudyStore.create(self.path.with_name("fresh"), self.secret, "ru")) as fresh:
            self.assertEqual(
                set(store._connection.execute(TABLES)), set(fresh._connection.execute(TABLES))
            )

    def test_a_new_study_has_its_language_and_no_title(self):
        StudyStore.create(self.path, self.secret, "ru").close()
        with closing(StudyStore.open(self.path, self.secret)) as store:
            self.assertEqual((store.language(), store.title()), ("ru", ""))
            self.assertEqual((store.words(), store.forgotten()), ([], []))

    def test_a_study_is_not_created_over_another(self):
        with closing(StudyStore.create(self.path, self.secret, "ru")) as store:
            store.set_title("Volunteers")
        with self.assertRaises(FileExistsError):
            StudyStore.create(self.path, self.secret, "en")
        with closing(StudyStore.open(self.path, self.secret)) as store:
            self.assertEqual((store.language(), store.title()), ("ru", "Volunteers"))

    def test_a_file_of_a_schema_nobody_can_convert_is_refused(self):
        for version in ("2", str(SCHEMA_VERSION + 1)):
            with self.subTest(version=version):
                self.path.unlink(missing_ok=True)
                self.old_file(
                    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);",
                    f"INSERT INTO meta VALUES ('schema', '{version}');",
                )
                with self.assertRaisesRegex(StorageError, "another version"):
                    StudyStore.open(self.path, self.secret)

    def test_a_file_of_schema_3_opens_with_its_title_and_words(self):
        self.old_file(
            STUDY_3,
            """
            INSERT INTO meta VALUES ('schema', '3');
            INSERT INTO study VALUES ('abc', 'ru', 'Volunteers', 'A guide.', 'A programme.', 'Notes.', 1.0, 2.0);
            INSERT INTO study_words VALUES ('abc', 'crowdfunding', 'proofreading', 3.0);
            INSERT INTO study_version VALUES ('abc', '2', '2026-01-01', 'AB', 'inbox', 4.0);
            INSERT INTO documents VALUES ('d1', 'abc', '', 'vocabulary', 'names', 'names.txt', 'Pacman', 5.0);
            """,
        )
        with closing(StudyStore.open(self.path, self.secret)) as store:
            self.assertEqual((store.language(), store.title()), ("ru", "Volunteers"))
            self.assertEqual(store.words(), ["crowdfunding"])
            self.assertEqual(store.forgotten(), [])
            self.assert_tables_of_a_new_file(store)

    def test_a_file_of_schema_4_opens_with_its_title_words_and_records(self):
        self.old_file(
            STUDY_4,
            """
            INSERT INTO meta VALUES ('schema', '4');
            INSERT INTO study VALUES ('abc', 'ru', 'Volunteers', 1.0, 2.0);
            INSERT INTO study_words VALUES ('abc', 'crowdfunding', 'proofreading', 3.0);
            INSERT INTO study_words VALUES ('abc', 'burnout', 'proofreading', 4.0);
            INSERT INTO forgotten VALUES (7, 'Interview 3-anonymized.txt', 100.0, 200.0);
            """,
        )
        with closing(StudyStore.open(self.path, self.secret)) as store:
            self.assertEqual((store.language(), store.title()), ("ru", "Volunteers"))
            self.assertEqual(store.words(), ["burnout", "crowdfunding"])
            self.assertEqual(store.forgotten(), [(7, "Interview 3-anonymized.txt", 100.0, 200.0)])
            self.assert_tables_of_a_new_file(store)
            # And it is a file of this schema from then on: it can be changed.
            store.add_word("fundraiser")
            store.set_title("Volunteers, 2026")
        with closing(StudyStore.open(self.path, self.secret)) as store:
            self.assertEqual(store.title(), "Volunteers, 2026")
            self.assertEqual(store.words(), ["burnout", "crowdfunding", "fundraiser"])

    def test_the_title_can_be_changed(self):
        with closing(StudyStore.create(self.path, self.secret, "ru")) as store:
            store.set_title("Volunteers")
        with closing(StudyStore.open(self.path, self.secret)) as store:
            self.assertEqual(store.title(), "Volunteers")

    def test_the_words_that_the_user_asked_to_remember(self):
        with closing(StudyStore.create(self.path, self.secret, "ru")) as store:
            store.add_word("отписка")
            store.add_word("задонатить")
            store.add_word("задонатить")
            self.assertEqual(store.words(), ["задонатить", "отписка"])
            store.remove_word("отписка")
            self.assertEqual(store.words(), ["задонатить"])

    def test_an_interview_that_was_saved_and_deleted_leaves_a_record(self):
        with closing(StudyStore.create(self.path, self.secret, "ru")) as store:
            store.add_forgotten("Interview 3", 100.0)
        with closing(StudyStore.open(self.path, self.secret)) as store:
            [(_, name, exported_at, forgotten_at)] = store.forgotten()
            self.assertEqual((name, exported_at), ("Interview 3", 100.0))
            self.assertGreater(forgotten_at, 100.0)


if __name__ == "__main__":
    unittest.main()
