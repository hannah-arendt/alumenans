"""Encryption of the study's SQLite files (SQLCipher, AES-256).

The study file and every interview file hold real names and the original,
un-anonymized speech. So every page of them, the WAL included, is
encrypted, and one study password opens them all.

The password is stretched once per unlock (PBKDF2-HMAC-SHA512) into a raw
256-bit key. Every file of the study is opened with that raw key plus the
study's salt, which SQLCipher stores as the file's first 16 bytes in the
clear. Raw keys skip SQLCipher's own per-file key derivation, so listing a
study with dozens of interviews costs one derivation, not one per file. And
since every file carries the salt, an interview file that is copied on its
own still opens with the password alone.

Nothing in a file records how its key was derived. `KDF_ITERATIONS`, the
hash and the normalization of the password are therefore part of the file
format: after a change to any of them, no existing study opens.

Python strings and bytes can't be wiped from memory, so the key lives in the
process until it exits; it is never written to disk or logged.
"""

from __future__ import annotations

import hashlib
import os
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from sqlcipher3 import dbapi2 as sqlite3

from alumenans.errors import UserError
from alumenans.i18n import t

KDF_ITERATIONS = 256_000
KEY_SIZE = 32
SALT_SIZE = 16
PLAIN_SQLITE_HEADER = b"SQLite format 3\x00"
MIN_PASSWORD_LENGTH = 8
# How long a connection waits for a file that another connection has
# locked, in seconds.
BUSY_TIMEOUT = 10


class CipherError(UserError):
    """A file cannot be opened with this secret. The message is written
    for the user."""


class WrongPassword(CipherError):
    kind = "wrong_password"

    def __init__(self) -> None:
        super().__init__(t("study.wrong_password"))


class NotEncrypted(CipherError):
    def __init__(self) -> None:
        super().__init__(t("study.not_encrypted"))


class OtherStudy(CipherError):
    def __init__(self) -> None:
        super().__init__(t("study.other_study"))


class NotAStudyFile(CipherError):
    def __init__(self) -> None:
        super().__init__(t("study.not_a_study_file"))


@dataclass(frozen=True, repr=False)
class StudySecret:
    """The study's salt and the key derived from its password."""

    salt: bytes
    key: bytes

    def __post_init__(self) -> None:
        if len(self.salt) != SALT_SIZE or len(self.key) != KEY_SIZE:
            raise ValueError("a study secret needs a 16-byte salt and a 32-byte key")

    def __repr__(self) -> str:
        return "StudySecret(<hidden>)"

    @staticmethod
    def derive(password: str, salt: bytes) -> "StudySecret":
        # NFC: the same password typed on another system may arrive with
        # a letter composed or decomposed, and must give the same key.
        secret = unicodedata.normalize("NFC", password).encode("utf-8")
        key = hashlib.pbkdf2_hmac("sha512", secret, salt, KDF_ITERATIONS, KEY_SIZE)
        return StudySecret(salt=salt, key=key)

    @classmethod
    def create(cls, password: str) -> "StudySecret":
        """Makes the secret of a new study: a new salt, and the key that
        `password` gives with it."""

        return cls.derive(password, os.urandom(SALT_SIZE))

    @classmethod
    def for_file(cls, path: str | Path, password: str) -> "StudySecret":
        """Makes the secret that `password` gives for the study of the
        file at `path`. Raises what `read_salt` raises."""

        return cls.derive(password, read_salt(path))

    def pragma_literal(self) -> str:
        # PRAGMA key takes no bound parameters, so the literal is built here,
        # from fixed-length bytes only: the password itself never reaches SQL.
        return f"\"x'{self.key.hex()}{self.salt.hex()}'\""


def read_salt(path: str | Path) -> bytes:
    """Returns the salt that the encrypted file at `path` starts with.
    Raises NotEncrypted if the file is a plaintext SQLite database, and
    NotAStudyFile if it cannot be read or is too short."""

    try:
        with Path(path).open("rb") as file:
            header = file.read(SALT_SIZE)
    except OSError as error:
        raise NotAStudyFile() from error
    if header == PLAIN_SQLITE_HEADER:
        raise NotEncrypted()
    if len(header) != SALT_SIZE:
        raise NotAStudyFile()
    return header


def create(path: str | Path, secret: StudySecret) -> sqlite3.Connection:
    """Makes a new encrypted database at `path` and returns a connection
    to it. Raises FileExistsError if there is something at `path` already."""

    target = Path(path)
    if target.exists():
        raise FileExistsError(str(target))
    try:
        return _connect(target, secret)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def open(path: str | Path, secret: StudySecret) -> sqlite3.Connection:
    """Opens the encrypted database at `path` and returns a connection to
    it.

    Raises FileNotFoundError if there is no file at `path`. Raises
    NotEncrypted or NotAStudyFile if the file is not an encrypted database
    (see `read_salt`), OtherStudy if it was made with another salt, and
    WrongPassword if the key does not decrypt it. A damaged file also
    raises WrongPassword: SQLCipher cannot tell the two apart."""

    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(str(target))
    if read_salt(target) != secret.salt:
        raise OtherStudy()
    return _connect(target, secret)


def _connect(target: Path, secret: StudySecret) -> sqlite3.Connection:
    # The connection may be used on another thread than the one that opened
    # it. Whoever holds it must serialize its use.
    connection = sqlite3.connect(str(target), timeout=BUSY_TIMEOUT, check_same_thread=False)
    try:
        # A wrong key is an ordinary event here; SQLCipher would otherwise
        # write its own error lines to stderr.
        connection.execute("PRAGMA cipher_log_level = NONE")
        connection.execute(f"PRAGMA key = {secret.pragma_literal()}")
        # Pinned so that a future SQLCipher can't change the file format.
        connection.execute("PRAGMA cipher_compatibility = 4")
        try:
            connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except sqlite3.DatabaseError as error:
            # Only this code means that the first page did not decrypt. Any
            # other error, such as a locked file, is not about the password.
            if error.sqlite_errorcode != sqlite3.SQLITE_NOTADB:
                raise
            raise WrongPassword() from error
        # Temporary tables and VACUUM's work copy stay in memory.
        connection.execute("PRAGMA temp_store = MEMORY")
    except BaseException:
        connection.close()
        raise
    return connection


def cipher_details(connection: sqlite3.Connection) -> dict[str, str]:
    """Returns the versions of SQLCipher and of the library that it
    encrypts with, as the connection reports them."""

    def one(pragma: str) -> str:
        row = connection.execute(f"PRAGMA {pragma}").fetchone()
        return str(row[0]) if row else ""

    return {
        "version": one("cipher_version"),
        "provider": one("cipher_provider"),
        "provider_version": one("cipher_provider_version"),
    }
