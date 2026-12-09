#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The study: what twenty interviews have in common.

The guide and the study programme belong not to an individual recording
but to the whole series. Without this concept, every interview drags along its
own copy of the shared documents, and the program doesn't know that twenty
recordings are one piece of work.

The design is deliberately simple: the study file sits in the study folder
and knows nothing about the individual interviews. Each of them has its
own file in the same folder, so it can be moved or handed to a colleague
without dragging everything else along.
"""

from __future__ import annotations

import re
import time
import uuid
from pathlib import Path
from typing import Any

from alumenans.i18n import t
from alumenans.storage import cipher
from alumenans.storage.cipher import StudySecret
# The SQLCipher driver under the stdlib name: its exceptions, Row and Binary
# are its own, and `except sqlite3.Error` must catch them.
from sqlcipher3 import dbapi2 as sqlite3


STUDY_FILE_NAME = ".study.alumenans"
SCHEMA_VERSION = 3
# The kind of a study document that is a vocabulary.
VOCABULARY_KIND = "vocabulary"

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
    guide      TEXT NOT NULL DEFAULT '',
    programme  TEXT NOT NULL DEFAULT '',
    notes      TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

-- The study vocabulary: words missing from an ordinary dictionary that
-- people in this field say all the time, such as "crowdfunding". It serves
-- proofreading, not names: it has nothing to do with anonymization. The
-- source says where a word came from: 'proofreading' or 'study'.
CREATE TABLE IF NOT EXISTS study_words (
    study_id   TEXT NOT NULL,
    word       TEXT NOT NULL,
    source     TEXT NOT NULL DEFAULT '',
    added_at   REAL NOT NULL,
    PRIMARY KEY (study_id, word)
);

-- The lead puts the study file together and hands it out to the team. The
-- version is kept so that it shows in the window and travels with the
-- export: otherwise nobody would know an interview followed an outdated
-- guide.
CREATE TABLE IF NOT EXISTS study_version (
    study_id   TEXT PRIMARY KEY,
    version    TEXT NOT NULL DEFAULT '',
    issued_at  TEXT NOT NULL DEFAULT '',
    issued_by  TEXT NOT NULL DEFAULT '',
    inbox      TEXT NOT NULL DEFAULT '',
    imported_at REAL NOT NULL DEFAULT 0
);

-- Study documents: the desk research, notes on the field, meeting
-- notes, notes on a single conversation. The guide and the programme are
-- separate columns of the study itself, since the program needs them all
-- the time; everything else goes here, as it has no predefined place and
-- shouldn't have one.
CREATE TABLE IF NOT EXISTS documents (
    id           TEXT PRIMARY KEY,
    study_id     TEXT NOT NULL,
    interview_id TEXT NOT NULL DEFAULT '',
    kind         TEXT NOT NULL DEFAULT 'document',
    title        TEXT NOT NULL DEFAULT '',
    filename     TEXT NOT NULL DEFAULT '',
    text         TEXT NOT NULL DEFAULT '',
    added_at     REAL NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS documents_by_file
    ON documents (study_id, interview_id, filename);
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
            elif _schema_version(connection) != str(SCHEMA_VERSION):
                # A file made by another version of the program is refused:
                # there is no conversion between versions.
                raise StudyError(t("study.other_version"))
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

    def save_study(
        self,
        study_id: str,
        *,
        title: str | None = None,
        guide: str | None = None,
        programme: str | None = None,
        notes: str | None = None,
    ) -> None:
        assignments = ["updated_at = ?"]
        values: list[Any] = [time.time()]
        for column, value in (
            ("title", title),
            ("guide", guide),
            ("programme", programme),
            ("notes", notes),
        ):
            if value is not None:
                assignments.append(f"{column} = ?")
                values.append(str(value))
        values.append(study_id)
        connection = self.connect()
        with connection:
            connection.execute(
                f"UPDATE study SET {', '.join(assignments)} WHERE id = ?", values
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

    def add_vocabulary(self, study_id: str, path: str | Path) -> str:
        """Copies a vocabulary file into the study: a plain list of words
        and names, one entry per line (see `alumenans.lexicon`). It is kept
        as one of the study's documents, under the file's name; the same
        name again replaces it."""

        source = Path(path)
        try:
            text = source.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as error:
            raise StudyError(t("study.vocabulary_unreadable", name=source.name)) from error
        return self.save_document(
            study_id, filename=source.name, text=text, kind=VOCABULARY_KIND
        )

    def vocabularies(self, study_id: str) -> list[str]:
        """The text of each of the study's vocabularies: its own words, to
        which the person adds one at a time, and the files added to it."""

        return ["\n".join(self.words(study_id))] + [
            document["text"]
            for document in self.documents(study_id)
            if document["kind"] == VOCABULARY_KIND
        ]

    # -- study version -----------------------------------------------------

    def save_version(self, study_id: str, **fields) -> None:
        connection = self.connect()
        with connection:
            connection.execute(
                "INSERT INTO study_version"
                " (study_id, version, issued_at, issued_by, inbox, imported_at)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(study_id) DO UPDATE SET version = excluded.version,"
                " issued_at = excluded.issued_at, issued_by = excluded.issued_by,"
                " inbox = excluded.inbox, imported_at = excluded.imported_at",
                (
                    study_id,
                    str(fields.get("version") or ""),
                    str(fields.get("issued_at") or ""),
                    str(fields.get("issued_by") or ""),
                    str(fields.get("inbox") or ""),
                    time.time(),
                ),
            )

    def version(self, study_id: str) -> dict:
        line = self.connect().execute(
            "SELECT version, issued_at, issued_by, inbox, imported_at"
            " FROM study_version WHERE study_id = ?",
            (study_id,),
        ).fetchone()
        return dict(line) if line else {
            "version": "", "issued_at": "", "issued_by": "", "inbox": "",
            "imported_at": 0,
        }

    # -- documents ---------------------------------------------------------

    def save_document(
        self,
        study_id: str,
        *,
        filename: str,
        text: str,
        kind: str = "document",
        title: str = "",
        interview_id: str = "",
    ) -> str:
        """Puts a document into the study. Same file, same record."""

        name = str(filename or "").strip()
        if not name:
            raise StudyError(t("study.document_needs_name"))
        identifier = uuid.uuid4().hex
        connection = self.connect()
        with connection:
            connection.execute(
                "INSERT INTO documents"
                " (id, study_id, interview_id, kind, title, filename, text, added_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(study_id, interview_id, filename) DO UPDATE SET"
                " kind = excluded.kind, title = excluded.title,"
                " text = excluded.text, added_at = excluded.added_at",
                (
                    identifier,
                    study_id,
                    str(interview_id or ""),
                    str(kind or "document"),
                    str(title or Path(name).stem),
                    name,
                    str(text or ""),
                    time.time(),
                ),
            )
            row = connection.execute(
                "SELECT id FROM documents"
                " WHERE study_id = ? AND interview_id = ? AND filename = ?",
                (study_id, str(interview_id or ""), name),
            ).fetchone()
        return str(row["id"]) if row else identifier

    def documents(self, study_id: str, interview_id: str | None = None) -> list[dict]:
        """The series' documents; with an interview given, only its notes."""

        query = (
            "SELECT id, interview_id, kind, title, filename, text, added_at"
            " FROM documents WHERE study_id = ?"
        )
        values: list[Any] = [study_id]
        if interview_id is not None:
            query += " AND interview_id = ?"
            values.append(str(interview_id))
        query += " ORDER BY kind, title"
        return [dict(row) for row in self.connect().execute(query, values)]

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
            "guide": str(row["guide"]),
            "programme": str(row["programme"]),
            "notes": str(row["notes"]),
            "updated_at": float(row["updated_at"]),
        }


def _schema_version(connection: sqlite3.Connection) -> str | None:
    try:
        row = connection.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
    except sqlite3.Error:
        return None
    return None if row is None else str(row[0])
