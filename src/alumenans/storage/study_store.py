#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The study file: what the interviews of one study folder share.

It sits in the study folder and holds the study's title, the language of
its recordings, the words the person asked proofreading to remember, and a
line about each interview that was saved for others and then deleted. It
knows nothing else about the interviews: each has a file of its own in
the same folder.

A file of an earlier schema is converted when it is opened (`MIGRATIONS`);
one made by a newer version of the program is refused.
"""

from __future__ import annotations

import re
import time
import uuid
from pathlib import Path

from alumenans.i18n import t
from alumenans.storage import cipher
from alumenans.storage.cipher import StudySecret
# The SQLCipher driver under the stdlib name: its exceptions, Row and Binary
# are its own, and `except sqlite3.Error` must catch them.
from sqlcipher3 import dbapi2 as sqlite3


STUDY_FILE_NAME = ".study.alumenans"
SCHEMA_VERSION = 4

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS study (
    id         TEXT PRIMARY KEY,
    -- The code of the language the interviews are recorded in. Set when
    -- the study is created and never changed.
    language   TEXT NOT NULL,
    title      TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

-- The study vocabulary: words missing from an ordinary dictionary that
-- people in this field say all the time, such as "crowdfunding". It serves
-- proofreading, not names: it has nothing to do with anonymization. The
-- source says where a word came from: 'proofreading' is the person's
-- "remember this word".
CREATE TABLE IF NOT EXISTS study_words (
    study_id   TEXT NOT NULL,
    word       TEXT NOT NULL,
    source     TEXT NOT NULL DEFAULT '',
    added_at   REAL NOT NULL,
    PRIMARY KEY (study_id, word)
);

-- An interview whose anonymized text was saved and whose file was then
-- deleted: all that is left of it here. Only the name its saved files
-- carry: the name it was worked on under may be the respondent's.
CREATE TABLE IF NOT EXISTS forgotten (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL,
    exported_at  REAL NOT NULL,
    forgotten_at REAL NOT NULL
);
"""

class StudyError(RuntimeError):
    """A study file error that can be shown to the person."""


def study_path_for(folder: str | Path) -> Path:
    return Path(folder).expanduser() / STUDY_FILE_NAME


class StudyStore:
    """The study file. Opened on demand, like the project file."""

    def __init__(self, path: str | Path, secret: StudySecret) -> None:
        self.path = Path(path).expanduser()
        self._secret = secret
        self._connection: sqlite3.Connection | None = None

    # -- lifecycle ---------------------------------------------------------

    def connect(self) -> sqlite3.Connection:
        if self._connection is not None:
            return self._connection
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = cipher.connect(self.path, self._secret)
        except cipher.CipherError as error:
            raise StudyError(str(error)) from error
        except (OSError, sqlite3.Error) as error:
            raise StudyError(
                t("study.open_failed", error=error)
            ) from error
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA foreign_keys = ON")
            if not connection.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]:
                connection.executescript(SCHEMA)
                connection.execute(
                    "INSERT INTO meta (key, value) VALUES ('schema', ?)", (str(SCHEMA_VERSION),)
                )
                connection.commit()
            else:
                _migrate(connection)
        except BaseException:
            connection.close()
            raise
        self._connection = connection
        return connection

    def close(self) -> None:
        if self._connection is not None:
            try:
                self._connection.commit()
            finally:
                self._connection.close()
            self._connection = None

    def __enter__(self) -> "StudyStore":
        self.connect()
        return self

    def __exit__(self, *_exception) -> None:
        self.close()

    # -- the study itself --------------------------------------------------

    def ensure_study(self, language: str | None = None) -> str:
        """The id of the file's study. A new file gets its study here, in
        the language given; the language of an existing study stays."""

        connection = self.connect()
        row = connection.execute(
            "SELECT id FROM study ORDER BY created_at LIMIT 1"
        ).fetchone()
        if row is not None:
            return str(row["id"])
        if not language:
            raise ValueError("a new study needs a language")
        identifier = uuid.uuid4().hex
        now = time.time()
        with connection:
            connection.execute(
                "INSERT INTO study (id, language, created_at, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (identifier, language, now, now),
            )
        return identifier

    def set_title(self, study_id: str, title: str) -> None:
        connection = self.connect()
        with connection:
            connection.execute(
                "UPDATE study SET title = ?, updated_at = ? WHERE id = ?", (title, time.time(), study_id)
            )

    # -- study vocabulary --------------------------------------------------

    def add_word(self, study_id: str, word: str, source: str = "proofreading") -> str:
        """A field word: «задонатить» ("to donate"), «отписка»
        ("unsubscribing"). Not a name or a title."""

        clean = re.sub(r"\s+", " ", str(word or "")).strip()
        if not clean or len(clean) > 80:
            raise StudyError(t("study.bad_word"))
        connection = self.connect()
        with connection:
            connection.execute(
                "INSERT OR IGNORE INTO study_words (study_id, word, source, added_at)"
                " VALUES (?, ?, ?, ?)",
                (study_id, clean, str(source or ""), time.time()),
            )
        return clean

    def words(self, study_id: str) -> list[str]:
        return [
            line["word"]
            for line in self.connect().execute(
                "SELECT word FROM study_words WHERE study_id = ? ORDER BY word",
                (study_id,),
            )
        ]

    def remove_word(self, study_id: str, word: str) -> None:
        connection = self.connect()
        with connection:
            connection.execute(
                "DELETE FROM study_words WHERE study_id = ? AND word = ?",
                (study_id, str(word or "")),
            )

    # -- interviews that were saved for others and deleted ---------------------

    def add_forgotten(self, name: str, exported_at: float) -> None:
        connection = self.connect()
        with connection:
            connection.execute(
                "INSERT INTO forgotten (name, exported_at, forgotten_at) VALUES (?, ?, ?)",
                (name, exported_at, time.time()),
            )

    def forgotten(self) -> list[dict]:
        return [
            dict(row)
            for row in self.connect().execute(
                "SELECT id, name, exported_at, forgotten_at FROM forgotten ORDER BY id"
            )
        ]

    def load_study(self) -> dict | None:
        connection = self.connect()
        row = connection.execute(
            "SELECT * FROM study ORDER BY created_at LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        identifier = str(row["id"])
        return {
            "id": identifier,
            "language": str(row["language"]),
            "title": str(row["title"]),
            "updated_at": float(row["updated_at"]),
        }


def _from_3(connection: sqlite3.Connection) -> None:
    """Schema 3 kept the study's guide, programme and notes, the version of
    the file a study lead handed out, and documents attached to the study.
    Schema 4 keeps none of them, and gains the lines about interviews that
    were saved for others and deleted.

    The tables are spelled out here as schema 4 has them, and not taken
    from `SCHEMA`: a step is written once, and a later schema must not
    change what it makes."""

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


# What brings a file of a schema to the next one. Each runs in the
# transaction that also writes the new version.
MIGRATIONS = {3: _from_3}


def _migrate(connection: sqlite3.Connection) -> None:
    """Brings a file of an earlier schema to this one, step by step. A file
    of a schema this program does not know, a newer one say, is refused."""

    version = _schema_version(connection)
    while version != str(SCHEMA_VERSION):
        step = MIGRATIONS.get(int(version)) if (version or "").isdigit() else None
        if step is None:
            raise StudyError(t("study.other_version"))
        # Spelled out: the driver opens no transaction for a change of tables.
        connection.execute("BEGIN")
        try:
            step(connection)
            version = str(int(version) + 1)
            connection.execute("UPDATE meta SET value = ? WHERE key = 'schema'", (version,))
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise


def _schema_version(connection: sqlite3.Connection) -> str | None:
    try:
        row = connection.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
    except sqlite3.Error:
        return None
    return None if row is None else str(row[0])
