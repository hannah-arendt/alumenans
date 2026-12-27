"""The study file: what the interviews of one study share.

It holds the study's title, the language of its recordings, the study's
vocabulary, and a record of each interview that was deleted after its
anonymized text had been saved. It knows nothing else about the
interviews: each has a file of its own.

A file of an earlier schema is converted when it is opened (`MIGRATIONS`).
"""

from __future__ import annotations

import time
from pathlib import Path

from sqlcipher3 import dbapi2 as sqlite3

from alumenans.storage import database
from alumenans.storage.cipher import StudySecret

STUDY_FILE_NAME = ".study.alumenans"
SCHEMA_VERSION = 5

SCHEMA = """
-- What is known about the study. One row.
CREATE TABLE study (
    id       INTEGER PRIMARY KEY CHECK (id = 1),
    -- The code of the language that the interviews are recorded in. It is
    -- set when the study is created and never changed.
    language TEXT NOT NULL,
    title    TEXT NOT NULL
);

-- The study's vocabulary: the words that the user asked the study to
-- remember.
CREATE TABLE vocabulary (
    word TEXT PRIMARY KEY
);

-- An interview whose anonymized text was saved and whose file was then
-- deleted: all that is left of it here. Only the name that its saved file
-- carries: the name that it was worked on under may be the respondent's.
CREATE TABLE forgotten (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL,
    exported_at  REAL NOT NULL,
    forgotten_at REAL NOT NULL
);
"""


class StudyStore:
    """An open study file."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @classmethod
    def create(cls, path: str | Path, secret: StudySecret, language: str) -> StudyStore:
        """Makes the study file of a new study at `path`, and opens it.
        `language` is the code of the language that the study's interviews
        are recorded in. The study has no title yet.

        Raises FileExistsError if there is something at `path` already,
        and database.StorageError if the file cannot be written."""

        def fill(connection: sqlite3.Connection) -> None:
            connection.execute("INSERT INTO study VALUES (1, ?, '')", (language,))

        return cls(database.create(path, secret, FORMAT, fill))

    @classmethod
    def open(cls, path: str | Path, secret: StudySecret) -> StudyStore:
        """Opens the study file at `path`. Raises what `database.open`
        raises."""

        return cls(database.open(path, secret, FORMAT))

    def close(self) -> None:
        self._connection.close()

    # -- the study itself --------------------------------------------------

    def language(self) -> str:
        """Returns the code of the language of the study's recordings."""

        [language] = self._connection.execute("SELECT language FROM study").fetchone()
        return language

    def title(self) -> str:
        """Returns the title of the study, which is empty until it is set."""

        [title] = self._connection.execute("SELECT title FROM study").fetchone()
        return title

    def set_title(self, title: str) -> None:
        with self._connection:
            self._connection.execute("UPDATE study SET title = ?", (title,))

    # -- the vocabulary ----------------------------------------------------

    def words(self) -> list[str]:
        """Returns the words of the vocabulary, sorted."""

        return [word for [word] in self._connection.execute("SELECT word FROM vocabulary ORDER BY word")]

    def add_word(self, word: str) -> None:
        """Adds a word to the vocabulary, unless it is there already."""

        with self._connection:
            self._connection.execute("INSERT OR IGNORE INTO vocabulary VALUES (?)", (word,))

    def remove_word(self, word: str) -> None:
        with self._connection:
            self._connection.execute("DELETE FROM vocabulary WHERE word = ?", (word,))

    # -- interviews that were saved for others and deleted -----------------

    def add_forgotten(self, name: str, exported_at: float) -> None:
        """Records that an interview was deleted now. `name` is the name
        of the file that its anonymized text was saved as, at the time
        `exported_at`."""

        with self._connection:
            self._connection.execute(
                "INSERT INTO forgotten (name, exported_at, forgotten_at) VALUES (?, ?, ?)",
                (name, exported_at, time.time()),
            )

    def forgotten(self) -> list[tuple[int, str, float, float]]:
        """Returns the records of deleted interviews, oldest first. Each is
        an identifier, the name of the saved file, the time at which the
        text was saved, and the time at which the interview was deleted."""

        return self._connection.execute(
            "SELECT id, name, exported_at, forgotten_at FROM forgotten ORDER BY id"
        ).fetchall()


def _from_3(connection: sqlite3.Connection) -> None:
    """Schema 3 kept the study's guide, program and notes, the version of
    the file that a study lead handed out, and documents attached to the
    study. Schema 4 keeps none of them, and gains the records of
    interviews that were saved for others and deleted."""

    connection.execute("DROP TABLE study_version")
    connection.execute("DROP TABLE documents")
    connection.execute("ALTER TABLE study RENAME TO study_3")
    connection.execute(
        """
        CREATE TABLE study (
            id         TEXT PRIMARY KEY,
            language   TEXT NOT NULL,
            title      TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    connection.execute(
        "INSERT INTO study SELECT id, language, title, created_at, updated_at FROM study_3"
    )
    connection.execute("DROP TABLE study_3")
    connection.execute(
        """
        CREATE TABLE forgotten (
            id           INTEGER PRIMARY KEY,
            name         TEXT NOT NULL,
            exported_at  REAL NOT NULL,
            forgotten_at REAL NOT NULL
        )
        """
    )


def _from_4(connection: sqlite3.Connection) -> None:
    """Schema 4 gave the study an identifier and two timestamps, and gave
    every word of the vocabulary the study's identifier, a source and a
    timestamp. Nothing read any of them: a study file holds one study.
    Schema 5 keeps one row about the study and the bare words."""

    connection.execute("ALTER TABLE study RENAME TO study_4")
    connection.execute(
        """
        CREATE TABLE study (
            id       INTEGER PRIMARY KEY CHECK (id = 1),
            language TEXT NOT NULL,
            title    TEXT NOT NULL
        )
        """
    )
    connection.execute(
        "INSERT INTO study SELECT 1, language, title FROM study_4 ORDER BY created_at LIMIT 1"
    )
    connection.execute("DROP TABLE study_4")
    connection.execute("CREATE TABLE vocabulary (word TEXT PRIMARY KEY)")
    connection.execute("INSERT OR IGNORE INTO vocabulary SELECT word FROM study_words")
    connection.execute("DROP TABLE study_words")


MIGRATIONS = {3: _from_3, 4: _from_4}

FORMAT = database.Format(SCHEMA_VERSION, SCHEMA, MIGRATIONS)
