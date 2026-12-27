"""An encrypted SQLite file with a versioned schema.

A `Format` describes one kind of file: the tables of its current version,
and the steps that convert a file of an earlier version. `create` makes a
new file of a format. `open` opens an existing file, and converts it first
if it is of an earlier version. A file of a version that this app does not
know, such as a newer one, is refused.

Every file has a table `meta`, whose row `schema` holds the version of
the file's schema.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from sqlcipher3 import dbapi2 as sqlite3

from alumenans.errors import UserError
from alumenans.i18n import t
from alumenans.storage import cipher
from alumenans.storage.cipher import StudySecret


class StorageError(UserError):
    """A file cannot be used. The message is written for the user."""


@dataclass(frozen=True)
class Format:
    """One kind of file."""

    # The version of the schema that this app writes.
    version: int
    # The SQL that creates the tables of that version.
    schema: str
    # The steps that convert older files: the step under a version brings
    # a file of that version to the next one. A step runs inside the
    # transaction that also writes the new version number. A step is
    # written once and never changed: it spells out the tables that it
    # makes, and does not take them from `schema`, which later versions
    # change.
    migrations: Mapping[int, Callable[[sqlite3.Connection], None]]


def create(
    path: str | Path,
    secret: StudySecret,
    format: Format,
    fill: Callable[[sqlite3.Connection], None],
) -> sqlite3.Connection:
    """Makes a new file of `format` at `path` and returns a connection to
    it. `fill` is called with the connection, to write the first content
    of the file, and must not commit. The tables and that content are
    written in one transaction, so that a file never holds tables without
    content. If anything fails, no file is left.

    Raises FileExistsError if there is something at `path` already, and
    StorageError if the file cannot be written."""

    try:
        connection = cipher.create(path, secret)
    except sqlite3.Error as error:
        raise unusable(error) from error
    try:
        _prepare(connection)
        connection.executescript(f"BEGIN;\n{_META};\n{format.schema}")
        connection.execute("INSERT INTO meta VALUES ('schema', ?)", (str(format.version),))
        fill(connection)
        connection.commit()
    except BaseException as error:
        connection.close()
        delete(path)
        if isinstance(error, sqlite3.Error):
            raise unusable(error) from error
        raise
    return connection


def open(path: str | Path, secret: StudySecret, format: Format) -> sqlite3.Connection:
    """Opens the file of `format` at `path` and returns a connection to it.
    A file of an earlier version is converted first.

    Raises FileNotFoundError if there is no file at `path`, and
    cipher.CipherError if the secret does not open it. Raises StorageError
    if the file is of a version that this app does not know, is not a file
    of this module's making, or cannot be read or converted."""

    try:
        connection = cipher.open(path, secret)
    except sqlite3.Error as error:
        raise unusable(error) from error
    try:
        _prepare(connection)
        _convert(connection, format)
    except BaseException as error:
        connection.close()
        if isinstance(error, sqlite3.Error):
            raise unusable(error) from error
        raise
    return connection


def delete(path: str | Path) -> None:
    """Deletes the file at `path`, with the two files that SQLite keeps
    beside it while the file is open, and leaves behind after a crash."""

    for suffix in ("", "-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)


def unusable(error: Exception) -> StorageError:
    """Returns the error to raise for a file that failed with `error`."""

    return StorageError(t("storage.open_failed", error=error))


_META = "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"


def _prepare(connection: sqlite3.Connection) -> None:
    # With a write-ahead log, a commit is one flush to the disk and a
    # reader does not block the writer. The log is folded into the file
    # when its last connection closes.
    connection.execute("PRAGMA journal_mode = WAL")
    # SQLite enforces foreign keys only on a connection that asks for it.
    connection.execute("PRAGMA foreign_keys = ON")


def _convert(connection: sqlite3.Connection, format: Format) -> None:
    """Brings a file of an earlier version to the version of `format`,
    step by step."""

    version = _version(connection)
    while version != format.version:
        step = format.migrations.get(version)
        if step is None:
            raise StorageError(t("storage.other_version"))
        # The driver does not open a transaction before a statement that
        # changes tables, so it is opened here.
        connection.execute("BEGIN")
        try:
            step(connection)
            version += 1
            connection.execute("UPDATE meta SET value = ? WHERE key = 'schema'", (str(version),))
            connection.execute("COMMIT")
        except Exception as error:
            connection.execute("ROLLBACK")
            raise unusable(error) from error


def _version(connection: sqlite3.Connection) -> int | None:
    """Returns the version of the file's schema, or None if the file does
    not say."""

    try:
        row = connection.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
    except sqlite3.Error:
        return None
    return int(row[0]) if row is not None and row[0].isdecimal() else None
