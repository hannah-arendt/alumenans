"""The interview file: where one interview is kept.

One encrypted file per interview, in the study folder. It holds the
transcript as transcription returned it, written once and never changed,
and the interview as it stands now: the transcript and the person's
annotations of it. A change rewrites the rows of the turns it touched and
the annotations that differ, in one transaction. Beside that it holds what
the person calls the interview, the tab it was left on, and what was saved
of it for others.

A file of an earlier schema is converted when it is opened (`MIGRATIONS`);
one made by a newer version of the program is refused.
"""

from __future__ import annotations

import json
import re
import time
import zlib
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

# The SQLCipher driver under the stdlib name: its exceptions are its own.
from sqlcipher3 import dbapi2 as sqlite3

from alumenans.document.interview import (
    Apart,
    Dismissal,
    Entity,
    Hint,
    Interview,
    Masked,
    Mention,
    SpeakerName,
    Visible,
)
from alumenans.document.transcript import Author, Transcript, Turn, Word, changed_turns
from alumenans.i18n import t
from alumenans.storage import cipher
from alumenans.storage.cipher import StudySecret

# Two-part on purpose: the study file (".study.alumenans") shares the folder,
# and no recording name can turn into it.
INTERVIEW_SUFFIX = ".interview.alumenans"
SCHEMA_VERSION = 11

SCHEMA = """
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- The transcript as transcription returned it, compressed. One row.
CREATE TABLE machine_transcript (
    id      INTEGER PRIMARY KEY CHECK (id = 1),
    content BLOB NOT NULL
);

-- The counters of the interview value. One row.
CREATE TABLE document (
    id               INTEGER PRIMARY KEY CHECK (id = 1),
    revision         INTEGER NOT NULL,
    next_word_id     INTEGER NOT NULL,
    next_turn_id     INTEGER NOT NULL,
    next_entity_id   INTEGER NOT NULL
);

CREATE TABLE turns (
    id      INTEGER PRIMARY KEY,
    ordinal INTEGER NOT NULL,
    speaker INTEGER NOT NULL
);

CREATE TABLE words (
    id         INTEGER PRIMARY KEY,
    turn_id    INTEGER NOT NULL REFERENCES turns (id) ON DELETE CASCADE,
    ordinal    INTEGER NOT NULL,
    text       TEXT NOT NULL,
    start      REAL NOT NULL,
    end        REAL NOT NULL,
    confidence REAL,
    author     TEXT NOT NULL,
    origin     TEXT NOT NULL, -- machine word identifiers, as a JSON list
    alternatives TEXT NOT NULL -- [wording, relative probability] pairs, as a JSON list
);

CREATE INDEX words_by_turn ON words (turn_id, ordinal);

-- What is known about the interview besides its transcript. One row.
CREATE TABLE interview (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    recording   TEXT NOT NULL,  -- the recording's file name
    duration    REAL NOT NULL,
    language    TEXT NOT NULL,  -- the code of the language it is recorded in
    name        TEXT NOT NULL,  -- what the person calls the interview
    stage       TEXT NOT NULL,  -- the tab it was left on
    -- What the files written for others call it, and the anonymized text
    -- as it was last saved: at which revision, when, under which file name.
    export_name       TEXT NOT NULL,
    exported_revision INTEGER,
    exported_at       REAL,
    exported_file     TEXT
);

-- The annotations. Their words and turns are checked when the interview is
-- built, not by the database: an edit deletes and rewrites a turn's words.

-- A person, organization or place that the interview names.
CREATE TABLE entities (
    id        INTEGER PRIMARY KEY,
    category  TEXT NOT NULL,
    masked    INTEGER NOT NULL, -- 0: left visible
    pseudonym TEXT,             -- the one the person typed; NULL: worked out
    name      TEXT              -- what the person calls it, if anything
);

-- A run of words that names an entity.
CREATE TABLE mentions (
    first_word INTEGER PRIMARY KEY,
    last_word  INTEGER NOT NULL,
    entity     INTEGER NOT NULL REFERENCES entities (id)
);

-- A run of words that the person moved out of an entity.
CREATE TABLE aparts (
    first_word INTEGER NOT NULL,
    last_word  INTEGER NOT NULL,
    entity     INTEGER NOT NULL REFERENCES entities (id),
    PRIMARY KEY (first_word, last_word, entity)
);

-- A run of words the program pointed at, where the person said no: to a
-- proofreading flag, or to personal data.
CREATE TABLE dismissals (
    first_word INTEGER NOT NULL,
    last_word  INTEGER NOT NULL,
    of         TEXT NOT NULL,
    PRIMARY KEY (first_word, last_word, of)
);

-- The turns at which a new topic begins, each with an optional title.
CREATE TABLE topic_marks (
    turn_id INTEGER PRIMARY KEY,
    title   TEXT NOT NULL
);

-- A speaker's real name, the entity it names, if the person said which,
-- and the entities the person moved it out of.
CREATE TABLE speakers (
    speaker INTEGER PRIMARY KEY,
    name    TEXT NOT NULL,
    entity  INTEGER REFERENCES entities (id),
    apart   TEXT NOT NULL -- entity identifiers, as a JSON list
);
"""


class InterviewFileError(RuntimeError):
    """The interview file can't be used; the text is for the person."""


@dataclass(frozen=True)
class Details:
    """What is known about an interview besides its transcript."""

    recording: str = ""
    duration: float = 0.0
    # The code of the language of the study it was made in. An interview
    # file travels alone, so it says its language itself.
    language: str = ""
    name: str = ""
    stage: str = "proofreading"
    export_name: str = ""
    # The revision the anonymized text was last saved at, when, and the
    # name of the file; None before it was ever saved.
    exported_revision: int | None = None
    exported_at: float | None = None
    exported_file: str | None = None


@dataclass(frozen=True)
class Summary:
    """What the list of a study's interviews shows about one interview file."""

    path: Path
    details: Details
    # Whether the anonymized text that was saved is of the interview as it
    # stands now.
    exported: bool
    # Where the files of the recording should be.
    recording_files: tuple[str, ...]


class InterviewStore:
    def __init__(self, path: str | Path, secret: StudySecret) -> None:
        self.path = Path(path).expanduser()
        self._secret = secret
        self._connection: sqlite3.Connection | None = None

    def connect(self) -> sqlite3.Connection:
        if self._connection is not None:
            return self._connection
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = cipher.connect(self.path, self._secret)
        except cipher.CipherError as error:
            raise InterviewFileError(str(error)) from error
        except (OSError, sqlite3.Error) as error:
            raise InterviewFileError(t("project.open_failed", error=error)) from error
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA foreign_keys = ON")
            if not connection.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]:
                with connection:
                    connection.executescript(SCHEMA)
                    connection.execute(
                        "INSERT INTO meta VALUES ('schema', ?)", (str(SCHEMA_VERSION),)
                    )
            else:
                _migrate(connection)
        except sqlite3.Error as error:
            # A file that cannot be written to, or that something else holds.
            connection.close()
            raise InterviewFileError(t("project.open_failed", error=error)) from error
        except BaseException:
            connection.close()
            raise
        self._connection = connection
        return connection

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def create(self, machine: Transcript, details: Details) -> None:
        """Starts the interview from a fresh transcription, replacing the
        interview and the details that the file held."""

        connection = self.connect()
        with connection:
            connection.execute("DELETE FROM turns")
            connection.execute("DELETE FROM document")
            connection.execute(
                "INSERT OR REPLACE INTO interview VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    details.recording,
                    details.duration,
                    details.language,
                    details.name,
                    details.stage,
                    details.export_name,
                    details.exported_revision,
                    details.exported_at,
                    details.exported_file,
                ),
            )
            connection.execute(
                "INSERT OR REPLACE INTO machine_transcript VALUES (1, ?)",
                (zlib.compress(json.dumps(_as_json(machine)).encode("utf-8")),),
            )
            self._write(connection, Interview(transcript=machine), machine.turns, None)

    def machine(self) -> Transcript | None:
        """The transcript as transcription returned it."""

        row = self.connect().execute("SELECT content FROM machine_transcript").fetchone()
        return None if row is None else _from_json(json.loads(zlib.decompress(row[0])))

    def load(self) -> Interview | None:
        """The interview as it stands now; None before the first transcription."""

        connection = self.connect()
        document = connection.execute(
            "SELECT revision, next_word_id, next_turn_id, next_entity_id FROM document"
        ).fetchone()
        if document is None:
            return None
        revision, next_word_id, next_turn_id, next_entity_id = document
        words: dict[int, list[Word]] = {}
        for turn_id, *word in connection.execute(
            "SELECT turn_id, id, text, start, end, confidence, author, origin, alternatives"
            " FROM words ORDER BY turn_id, ordinal"
        ):
            *plain, origin, alternatives = word
            words.setdefault(turn_id, []).append(
                _word(*plain, json.loads(origin), json.loads(alternatives))
            )
        turns = tuple(
            Turn(turn_id, speaker, tuple(words[turn_id]))
            for turn_id, speaker in connection.execute(
                "SELECT id, speaker FROM turns ORDER BY ordinal"
            )
        )
        return Interview(
            transcript=Transcript(turns, next_word_id, next_turn_id),
            mentions=frozenset(
                Mention((first, last), entity)
                for first, last, entity in connection.execute("SELECT * FROM mentions")
            ),
            aparts=frozenset(
                Apart((first, last), entity)
                for first, last, entity in connection.execute("SELECT * FROM aparts")
            ),
            dismissals=frozenset(
                Dismissal((first, last), Hint(of))
                for first, last, of in connection.execute("SELECT * FROM dismissals")
            ),
            entities={
                entity: Entity(entity, category, Masked(pseudonym) if masked else Visible(), name)
                for entity, category, masked, pseudonym, name in connection.execute(
                    "SELECT * FROM entities"
                )
            },
            topics=dict(connection.execute("SELECT * FROM topic_marks")),
            speakers={
                speaker: SpeakerName(name, entity, frozenset(json.loads(apart)))
                for speaker, name, entity, apart in connection.execute("SELECT * FROM speakers")
            },
            revision=revision,
            next_entity_id=next_entity_id,
        )

    def save(self, interview: Interview, previous: Interview) -> None:
        """Brings the file from `previous`, which it holds, to `interview`.

        Only the turns and the kinds of annotation that differ are rewritten.
        Going back to an earlier version is the same operation."""

        changed, removed = changed_turns(previous.transcript, interview.transcript)
        connection = self.connect()
        with connection:
            connection.executemany(
                "DELETE FROM turns WHERE id = ?", [(turn_id,) for turn_id in changed + removed]
            )
            turns = [interview.transcript.turn(turn_id) for turn_id in changed]
            self._write(connection, interview, turns, previous)

    # -- beside the transcript ------------------------------------------------

    def details(self) -> Details | None:
        row = self.connect().execute(f"SELECT {_DETAILS} FROM interview").fetchone()
        return None if row is None else Details(*row)

    def remember_recording(self, files) -> None:
        """Where the recording's files are, for the interview to find them
        again to be listened to. A file is in one of two places, and which
        one is written down: in the study's folder (the folder of this
        file), by its path from there, so that the study can be moved with
        its sound; or elsewhere on this computer, by its whole path. Kept
        beside the schema's version, as a fact that a file may lack."""

        folder = self.path.resolve().parent
        connection = self.connect()
        with connection:
            connection.execute(
                "INSERT OR REPLACE INTO meta VALUES ('recording_files', ?)",
                (json.dumps([_place(Path(file).resolve(), folder) for file in files]),),
            )

    def set_name(self, name: str) -> None:
        self._set(name=name)

    def set_stage(self, stage: str) -> None:
        self._set(stage=stage)

    def set_export_name(self, name: str) -> None:
        self._set(export_name=name)

    def remember_export(self, revision: int, file: str) -> None:
        """The anonymized text of this revision was saved now, as `file`."""

        self._set(exported_revision=revision, exported_at=time.time(), exported_file=file)

    def _set(self, **columns) -> None:
        connection = self.connect()
        with connection:
            connection.execute(
                f"UPDATE interview SET {', '.join(f'{column} = ?' for column in columns)}",
                tuple(columns.values()),
            )

    @staticmethod
    def _write(
        connection: sqlite3.Connection, interview: Interview, turns, previous: Interview | None
    ) -> None:
        """Inserts `turns`, which the file doesn't hold, and makes the order
        of turns, the counters and the annotations those of `interview`. Of
        the annotations, those that `previous` has the same are left alone."""

        transcript = interview.transcript
        connection.executemany(
            "INSERT INTO turns VALUES (?, 0, ?)", [(turn.id, turn.speaker) for turn in turns]
        )
        connection.executemany(
            "INSERT INTO words VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    word.id,
                    turn.id,
                    ordinal,
                    word.text,
                    word.start,
                    word.end,
                    word.confidence,
                    word.author.value,
                    json.dumps(word.origin),
                    json.dumps(word.alternatives, ensure_ascii=False),
                )
                for turn in turns
                for ordinal, word in enumerate(turn.words)
            ],
        )
        connection.executemany(
            "UPDATE turns SET ordinal = ? WHERE id = ?",
            [(ordinal, turn.id) for ordinal, turn in enumerate(transcript.turns)],
        )
        connection.execute(
            "INSERT OR REPLACE INTO document VALUES (1, ?, ?, ?, ?)",
            (
                interview.revision,
                transcript.next_word_id,
                transcript.next_turn_id,
                interview.next_entity_id,
            ),
        )

        def rewrite(table: str, rows: list[tuple]) -> None:
            connection.execute(f"DELETE FROM {table}")
            if rows:
                marks = ", ".join("?" * len(rows[0]))
                connection.executemany(f"INSERT INTO {table} VALUES ({marks})", rows)

        def differs(name: str) -> bool:
            return previous is None or getattr(interview, name) != getattr(previous, name)

        if any(map(differs, ("mentions", "aparts", "entities", "speakers"))):
            # The others refer to entities, so they leave first and return
            # last.
            connection.execute("DELETE FROM mentions")
            connection.execute("DELETE FROM aparts")
            connection.execute("DELETE FROM speakers")
            rewrite(
                "entities",
                [
                    (
                        entity.id,
                        entity.category,
                        isinstance(entity.decision, Masked),
                        getattr(entity.decision, "pseudonym", None),
                        entity.name,
                    )
                    for entity in interview.entities.values()
                ],
            )
            rewrite("mentions", [(*mention.span, mention.entity) for mention in interview.mentions])
            rewrite("aparts", [(*apart.span, apart.entity) for apart in interview.aparts])
            rewrite(
                "speakers",
                [
                    (speaker, named.name, named.entity, json.dumps(sorted(named.apart)))
                    for speaker, named in interview.speakers.items()
                ],
            )
        if differs("dismissals"):
            rewrite(
                "dismissals", [(*dismissal.span, dismissal.of.value) for dismissal in interview.dismissals]
            )
        if differs("topics"):
            rewrite("topic_marks", list(interview.topics.items()))


_DETAILS = (
    "recording, duration, language, name, stage,"
    " export_name, exported_revision, exported_at, exported_file"
)


def _from_10(connection: sqlite3.Connection) -> None:
    """Schema 10 kept the interview's guide and notes, a key archive and a
    revision nobody read. Schema 11 keeps the interview's name (it used to
    be read out of the recording's file name), the tab it was left on, and
    what was saved of it for others.

    The tables are spelled out here as schema 11 has them, and not taken
    from `SCHEMA`: a step is written once, and a later schema must not
    change what it makes."""

    row = connection.execute("SELECT recording, duration, language FROM interview").fetchone()
    # Schema 10 remembered every file of the recording by its whole path,
    # and found it by its name when the study's folder had been moved. A
    # file of that name in the study's folder is taken for it, this once.
    remembered = connection.execute("SELECT value FROM meta WHERE key = 'recording_files'").fetchone()
    if remembered is not None:
        folder = Path(connection.execute("PRAGMA database_list").fetchone()[2]).parent
        places = []
        for file in json.loads(remembered[0]):
            # A path may have been written on Windows and be read elsewhere.
            name = PureWindowsPath(file).name
            places.append({"in_study": name} if (folder / name).is_file() else {"elsewhere": file})
        connection.execute("UPDATE meta SET value = ? WHERE key = 'recording_files'", (json.dumps(places),))
    connection.execute("DROP TABLE key_archive")
    connection.execute("DROP TABLE interview")
    connection.execute(
        """
        CREATE TABLE interview (
            id          INTEGER PRIMARY KEY CHECK (id = 1),
            recording   TEXT NOT NULL,
            duration    REAL NOT NULL,
            language    TEXT NOT NULL,
            name        TEXT NOT NULL,
            stage       TEXT NOT NULL,
            export_name       TEXT NOT NULL,
            exported_revision INTEGER,
            exported_at       REAL,
            exported_file     TEXT
        )
        """
    )
    if row is not None:
        recording, duration, language = row
        connection.execute(
            "INSERT INTO interview (id, recording, duration, language, name, stage, export_name)"
            " VALUES (1, ?, ?, ?, ?, 'proofreading', '')",
            (recording, duration, language, Path(recording).stem),
        )
    connection.execute("ALTER TABLE document RENAME TO document_10")
    connection.execute(
        """
        CREATE TABLE document (
            id               INTEGER PRIMARY KEY CHECK (id = 1),
            revision         INTEGER NOT NULL,
            next_word_id     INTEGER NOT NULL,
            next_turn_id     INTEGER NOT NULL,
            next_entity_id   INTEGER NOT NULL
        )
        """
    )
    connection.execute(
        "INSERT INTO document SELECT id, revision, next_word_id, next_turn_id, next_entity_id"
        " FROM document_10"
    )
    connection.execute("DROP TABLE document_10")


# What brings a file of a schema to the next one. Each runs in the
# transaction that also writes the new version.
MIGRATIONS = {10: _from_10}


def _migrate(connection: sqlite3.Connection) -> None:
    """Brings a file of an earlier schema to this one, step by step. A file
    of a schema this program does not know, a newer one say, is refused."""

    version = _schema_version(connection)
    while version != str(SCHEMA_VERSION):
        step = MIGRATIONS.get(int(version)) if (version or "").isdigit() else None
        if step is None:
            raise InterviewFileError(t("project.other_version"))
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


_UNSAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_file_name(name: str) -> str:
    """A name as part of a file name: without what a file system refuses."""

    return _UNSAFE_NAME.sub("_", name).strip(" .")


def interview_path_for(media_path: str | Path, folder: str | Path) -> Path:
    """The interview file named after a recording. It lives in the study
    folder and not beside the recording, which may be deleted once the
    interview has been processed."""

    stem = safe_file_name(Path(media_path).expanduser().stem) or "interview"
    return Path(folder).expanduser() / f"{stem}{INTERVIEW_SUFFIX}"


def new_interview_path(media_path: str | Path, folder: str | Path) -> Path:
    """A file for a new interview of a recording: named after it, with a
    number if that name is taken."""

    path = interview_path_for(media_path, folder)
    stem = path.name[: -len(INTERVIEW_SUFFIX)]
    number = 1
    while path.exists():
        number += 1
        path = path.with_name(f"{stem}-{number}{INTERVIEW_SUFFIX}")
    return path


def summaries(
    folder: str | Path, secret: StudySecret, language: str
) -> tuple[list[Summary], list[tuple[str, str]]]:
    """The interviews in the folder of a study in this language, and the
    interview files that can't be read, each as the name of the file and
    the error. An interview in another language is one of those.

    An unreadable file is reported and not left out: it may be someone's
    whole interview. A file that was deleted while the folder was being
    read is left out."""

    home = Path(folder).expanduser()
    found = []
    unreadable = []
    for item in sorted(home.iterdir()) if home.is_dir() else ():
        if not item.name.endswith(INTERVIEW_SUFFIX):
            continue
        try:
            summary = summarize(item, secret)
            if summary is not None and summary.details.language != language:
                raise InterviewFileError(t("project.other_language"))
        except (cipher.CipherError, InterviewFileError, OSError, sqlite3.Error) as error:
            if item.exists():
                unreadable.append((item.name, str(error)))
            continue
        if summary is not None:
            found.append(summary)
    return found, unreadable


def summarize(path: str | Path, secret: StudySecret) -> Summary | None:
    """What the list of interviews shows about one existing file. None for
    a file that holds no interview yet. A file of an earlier schema is
    converted first; nothing else is changed.

    Raises cipher.CipherError for a file this study's password does not
    open, InterviewFileError for one made by a newer version, and
    FileNotFoundError for one that is no longer there."""

    with closing(cipher.connect(path, secret, read_only=True)) as connection:
        version = _schema_version(connection)
    if version is None:
        raise InterviewFileError(t("project.other_version"))
    if version != str(SCHEMA_VERSION):
        store = InterviewStore(path, secret)
        try:
            store.connect()
        finally:
            store.close()
    with closing(cipher.connect(path, secret, read_only=True)) as connection:
        row = connection.execute(f"SELECT {_DETAILS} FROM interview").fetchone()
        if row is None:
            return None
        details = Details(*row)
        [revision] = connection.execute("SELECT revision FROM document").fetchone()
        return Summary(
            Path(path),
            details,
            details.exported_revision == revision,
            tuple(_recording_files(connection, Path(path).resolve().parent)),
        )


def _place(file: Path, folder: Path) -> dict:
    """Where a file of a recording is, as it is written down: in the study's
    folder `folder` or under it, or elsewhere."""

    if file.is_relative_to(folder):
        return {"in_study": file.relative_to(folder).as_posix()}
    return {"elsewhere": str(file)}


def _recording_files(connection: sqlite3.Connection, folder: Path) -> list[str]:
    """Where the files of the recording should be, for an interview file
    in `folder`. A file that was in the study's folder is looked for in the
    folder the study is in now, and one that was elsewhere only there."""

    row = connection.execute("SELECT value FROM meta WHERE key = 'recording_files'").fetchone()
    places = [] if row is None else json.loads(row[0])
    # A bare path is how the first files of this schema wrote a place.
    places = [{"elsewhere": place} if isinstance(place, str) else place for place in places]
    return [str(folder / place["in_study"]) if "in_study" in place else place["elsewhere"] for place in places]


def _schema_version(connection: sqlite3.Connection) -> str | None:
    try:
        row = connection.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
    except sqlite3.Error:
        return None  # no such table: not a file of this program's making
    return None if row is None else str(row[0])


def _word(word_id, text, start, end, confidence, author, origin, alternatives) -> Word:
    """A word from its stored fields, the last two as JSON gave them."""

    return Word(
        word_id, text, start, end, confidence, Author(author), tuple(origin),
        tuple((other, share) for other, share in alternatives),
    )


def _as_json(transcript: Transcript) -> dict:
    return {
        "next_word_id": transcript.next_word_id,
        "next_turn_id": transcript.next_turn_id,
        "turns": [
            {
                "id": turn.id,
                "speaker": turn.speaker,
                "words": [
                    [word.id, word.text, word.start, word.end, word.confidence,
                     word.author.value, word.origin, word.alternatives]
                    for word in turn.words
                ],
            }
            for turn in transcript.turns
        ],
    }


def _from_json(data: dict) -> Transcript:
    return Transcript(
        tuple(
            Turn(
                turn["id"],
                turn["speaker"],
                tuple(_word(*word) for word in turn["words"]),
            )
            for turn in data["turns"]
        ),
        data["next_word_id"],
        data["next_turn_id"],
    )
