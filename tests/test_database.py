"""A file with a versioned schema: it is made whole, opened, and converted."""

import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from alumenans import i18n
from alumenans.storage import cipher, database
from alumenans.storage.cipher import StudySecret
from alumenans.storage.database import Format, StorageError


def setUpModule():
    i18n.set_language("en", persist=False)


def _from_1(connection):
    connection.execute("ALTER TABLE notes ADD COLUMN author TEXT NOT NULL DEFAULT ''")


def _from_2(connection):
    connection.execute("ALTER TABLE notes RENAME COLUMN text TO body")


FORMAT = Format(3, "CREATE TABLE notes (body TEXT NOT NULL, author TEXT NOT NULL DEFAULT '');", {1: _from_1, 2: _from_2})


def first_note(connection):
    connection.execute("INSERT INTO notes (body) VALUES ('first')")


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.path = self.folder / "notes.alumenans"
        self.secret = StudySecret(os.urandom(16), os.urandom(32))

    def version_1(self, version="1"):
        """Makes a file as version 1 of the format left it."""

        with closing(cipher.create(self.path, self.secret)) as old:
            old.executescript(
                "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                "CREATE TABLE notes (text TEXT NOT NULL);"
                "INSERT INTO notes VALUES ('old');"
                f"INSERT INTO meta VALUES ('schema', '{version}');"
            )

    def test_a_new_file_has_its_tables_and_its_first_content(self):
        database.create(self.path, self.secret, FORMAT, first_note).close()
        with closing(database.open(self.path, self.secret, FORMAT)) as connection:
            self.assertEqual(connection.execute("SELECT body, author FROM notes").fetchall(), [("first", "")])
            self.assertEqual(connection.execute("SELECT value FROM meta").fetchall(), [("3",)])

    def test_a_file_that_could_not_be_filled_is_not_left_behind(self):
        def failing(connection):
            first_note(connection)
            raise RuntimeError("no content")

        with self.assertRaisesRegex(RuntimeError, "no content"):
            database.create(self.path, self.secret, FORMAT, failing)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_file_is_not_created_over_another(self):
        database.create(self.path, self.secret, FORMAT, first_note).close()
        with self.assertRaises(FileExistsError):
            database.create(self.path, self.secret, FORMAT, lambda connection: None)
        with closing(database.open(self.path, self.secret, FORMAT)) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM notes").fetchone(), (1,))

    def test_a_missing_file_is_not_made_by_opening_it(self):
        with self.assertRaises(FileNotFoundError):
            database.open(self.path, self.secret, FORMAT)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_file_of_an_earlier_version_is_converted_step_by_step(self):
        self.version_1()
        with closing(database.open(self.path, self.secret, FORMAT)) as connection:
            self.assertEqual(connection.execute("SELECT body, author FROM notes").fetchall(), [("old", "")])
        with closing(cipher.open(self.path, self.secret)) as connection:
            self.assertEqual(connection.execute("SELECT value FROM meta").fetchall(), [("3",)])

    def test_a_file_of_a_version_nobody_can_convert_is_refused(self):
        for version in ("0", "4", "new"):
            with self.subTest(version=version):
                self.path.unlink(missing_ok=True)
                self.version_1(version)
                with self.assertRaisesRegex(StorageError, "another version"):
                    database.open(self.path, self.secret, FORMAT)

    def test_a_file_without_a_version_is_refused(self):
        with closing(cipher.create(self.path, self.secret)) as other:
            other.execute("CREATE TABLE notes (text TEXT NOT NULL)")
        with self.assertRaisesRegex(StorageError, "another version"):
            database.open(self.path, self.secret, FORMAT)

    def test_a_step_that_fails_changes_nothing_and_the_file_is_refused(self):
        def failing(connection):
            connection.execute("DROP TABLE notes")
            raise KeyError("recording")

        self.version_1()
        with self.assertRaisesRegex(StorageError, "Could not open the file"):
            database.open(self.path, self.secret, Format(3, FORMAT.schema, {1: _from_1, 2: failing}))
        # The first step was committed with its version, and the second left no trace.
        with closing(cipher.open(self.path, self.secret)) as connection:
            self.assertEqual(connection.execute("SELECT value FROM meta").fetchall(), [("2",)])
            self.assertEqual(connection.execute("SELECT text, author FROM notes").fetchall(), [("old", "")])

    @patch("alumenans.storage.cipher.BUSY_TIMEOUT", 0.05)
    def test_a_locked_file_cannot_be_opened_and_the_message_says_so(self):
        with closing(cipher.create(self.path, self.secret)) as holder:
            holder.execute("CREATE TABLE note (text TEXT)")
            holder.execute("BEGIN EXCLUSIVE")
            with self.assertRaisesRegex(StorageError, "locked"):
                database.open(self.path, self.secret, FORMAT)

    def test_deleting_a_file_takes_the_files_beside_it(self):
        connection = database.create(self.path, self.secret, FORMAT, first_note)
        self.addCleanup(connection.close)
        self.assertGreater(len(list(self.folder.iterdir())), 1)
        database.delete(self.path)
        self.assertEqual(list(self.folder.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
