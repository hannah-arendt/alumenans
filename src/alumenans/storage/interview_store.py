"""The interview file: where one interview is kept.

It holds the transcript as transcription returned it, written once and
never changed, and the interview as it stands now: the transcript and the
user's annotations of it. A change rewrites the rows of the turns that it
touched and the annotations that differ, in one transaction. Beside that
it holds the table of the speech model that the transcript was read from,
the interview's name, the tab that it was left on, where the files of its
recording are, and what was saved of it for others.

A file of an earlier schema is converted when it is opened (`MIGRATIONS`).
"""

from __future__ import annotations

import json
import time
import zlib
from dataclasses import astuple, dataclass, fields
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING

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
from alumenans.storage import database
from alumenans.storage.cipher import StudySecret

if TYPE_CHECKING:
    # The module of the table imports numpy, which the app does not load
    # until it needs it.
    from alumenans.document.speech_table import SpeechTable

# Two-part on purpose: the study file (".study.alumenans") shares the folder,
# and no recording name can turn into it.
INTERVIEW_SUFFIX = ".interview.alumenans"
SCHEMA_VERSION = 13

SCHEMA = """
-- The transcript as transcription returned it, compressed. One row.
CREATE TABLE machine_transcript (
    id      INTEGER PRIMARY KEY CHECK (id = 1),
    content BLOB NOT NULL
);

-- The table of the speech model for the recording, which the transcript
-- was read from. One row, or none: an interview that was transcribed
-- before tables were kept has no table.
CREATE TABLE speech_table (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    model         TEXT NOT NULL,    -- the name of the speech model
    pieces        TEXT NOT NULL,    -- the texts of its pieces, as a JSON list
    blank         INTEGER NOT NULL, -- the place of the blank in that list
    frame_seconds REAL NOT NULL,
    floor         REAL NOT NULL,
    frames        INTEGER NOT NULL,
    content       BLOB NOT NULL     -- the columns, compressed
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
    origin     TEXT NOT NULL  -- machine word identifiers, as a JSON list
);

CREATE INDEX words_by_turn ON words (turn_id, ordinal);

-- What is known about the interview besides its transcript. One row.
CREATE TABLE interview (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    duration    REAL NOT NULL,  -- of the recording, in seconds
    language    TEXT NOT NULL,  -- the code of the language it is recorded in
    name        TEXT NOT NULL,  -- what the user calls the interview
    stage       TEXT NOT NULL,  -- the tab it was left on
    -- What the files written for others call it, and the anonymized text
    -- as it was last saved: at which revision, when, under which file name.
    export_name       TEXT NOT NULL,
    exported_revision INTEGER,
    exported_at       REAL,
    exported_file     TEXT
);

-- Where the files of the recording are, in their order.
CREATE TABLE recording_files (
    ordinal  INTEGER PRIMARY KEY,
    -- 1: the file is in the folder of this interview file, or under it,
    -- and `path` is its path from that folder, with forward slashes.
    -- 0: the file is elsewhere, and `path` is its whole path.
    in_study INTEGER NOT NULL,
    path     TEXT NOT NULL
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


@dataclass(frozen=True)
class Details:
    """What an interview file stores about the interview besides its
    transcript and annotations. The fields are the columns of the table
    `interview`, in their order."""

    # The duration of the recording when it was transcribed, in seconds.
    duration: float
    # The code of the language of the recording.
    language: str
    # What the user calls the interview.
    name: str
    # The tab that the interview was left on.
    stage: str = "proofreading"
    # The name that the files written for others carry.
    export_name: str = ""
    # The revision at which the anonymized text was last saved, when, and
    # the name of the file. All are None before it was ever saved.
    exported_revision: int | None = None
    exported_at: float | None = None
    exported_file: str | None = None


@dataclass(frozen=True)
class Summary:
    """What a list of interviews shows about one interview file."""

    details: Details
    # Whether the anonymized text that was saved is of the interview as it
    # stands now.
    exported: bool
    # Where the files of the recording should be.
    recording_files: tuple[str, ...]


class InterviewStore:
    """An open interview file."""

    def __init__(self, path: Path, connection: sqlite3.Connection) -> None:
        self.path = path
        self._connection = connection

    @classmethod
    def create(
        cls,
        path: str | Path,
        secret: StudySecret,
        machine: Transcript,
        details: Details,
        table: SpeechTable | None = None,
    ) -> InterviewStore:
        """Makes the file of a new interview at `path`, and opens it.
        `machine` is the transcript as transcription returned it: the
        interview starts as that transcript, without annotations. `table`
        is the table of the speech model that the transcript was read
        from, if there is one.

        Raises FileExistsError if there is something at `path` already,
        and database.StorageError if the file cannot be written."""

        def fill(connection: sqlite3.Connection) -> None:
            _start(connection, machine, details, table)

        return cls(Path(path), database.create(path, secret, FORMAT, fill))

    @classmethod
    def open(cls, path: str | Path, secret: StudySecret) -> InterviewStore:
        """Opens the interview file at `path`. Raises what
        `database.open` raises."""

        return cls(Path(path), database.open(path, secret, FORMAT))

    def close(self) -> None:
        self._connection.close()

    def restart(self, machine: Transcript, details: Details, table: SpeechTable | None = None) -> None:
        """Replaces the interview with a new transcription of the same
        recording: `machine` becomes both the stored machine transcript
        and the interview, `details` replace the stored details, and
        `table` replaces the stored table of the speech model. The places
        of the recording's files stay."""

        with self._connection:
            _start(self._connection, machine, details, table)

    def machine(self) -> Transcript:
        """Returns the transcript as transcription returned it."""

        row = _held(self._connection.execute("SELECT content FROM machine_transcript").fetchone())
        return _from_json(json.loads(zlib.decompress(row[0])))

    def speech_table(self) -> SpeechTable | None:
        """Returns the table of the speech model for the recording, or
        None if the interview has none."""

        from alumenans.document.speech_table import SpeechTable

        row = self._connection.execute(
            "SELECT model, pieces, blank, frame_seconds, floor, frames, content FROM speech_table"
        ).fetchone()
        if row is None:
            return None
        model, pieces, *numbers, content = row
        return SpeechTable.from_content(model, tuple(json.loads(pieces)), *numbers, content)

    def load(self) -> Interview:
        """Returns the interview as it stands now."""

        connection = self._connection
        revision, next_word_id, next_turn_id, next_entity_id = _held(
            connection.execute(
                "SELECT revision, next_word_id, next_turn_id, next_entity_id FROM document"
            ).fetchone()
        )
        words: dict[int, list[Word]] = {}
        for turn_id, *word in connection.execute(
            "SELECT turn_id, id, text, start, end, confidence, author, origin"
            " FROM words ORDER BY turn_id, ordinal"
        ):
            *plain, origin = word
            words.setdefault(turn_id, []).append(_word(*plain, json.loads(origin)))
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
        with self._connection:
            self._connection.executemany(
                "DELETE FROM turns WHERE id = ?", [(turn_id,) for turn_id in changed + removed]
            )
            turns = [interview.transcript.turn(turn_id) for turn_id in changed]
            _write(self._connection, interview, turns, previous)

    # -- beside the transcript ------------------------------------------------

    def details(self) -> Details:
        return Details(*_held(self._connection.execute(f"SELECT {_DETAILS} FROM interview").fetchone()))

    def set_name(self, name: str) -> None:
        self._set(name=name)

    def set_stage(self, stage: str) -> None:
        self._set(stage=stage)

    def set_export_name(self, name: str) -> None:
        self._set(export_name=name)

    def remember_export(self, revision: int, file: str) -> None:
        """Records that the anonymized text of the revision `revision` was
        saved now, as the file `file`."""

        self._set(exported_revision=revision, exported_at=time.time(), exported_file=file)

    def _set(self, **columns) -> None:
        with self._connection:
            self._connection.execute(
                f"UPDATE interview SET {', '.join(f'{column} = ?' for column in columns)}",
                tuple(columns.values()),
            )

    def remember_recording(self, files) -> None:
        """Stores where the files of the recording are, in their order.

        A file in the folder of this interview file, or under it, is stored
        by its path from that folder, so that the folder can be moved
        together with its recordings. Any other file is stored by its
        whole path."""

        folder = self.path.resolve().parent
        rows = []
        for ordinal, file in enumerate(Path(file).resolve() for file in files):
            inside = file.is_relative_to(folder)
            rows.append((ordinal, inside, file.relative_to(folder).as_posix() if inside else str(file)))
        with self._connection:
            self._connection.execute("DELETE FROM recording_files")
            self._connection.executemany("INSERT INTO recording_files VALUES (?, ?, ?)", rows)

    def recording_files(self) -> tuple[str, ...]:
        """Returns where the files of the recording should be now, in their
        order. A file that was stored by its path from the folder of this
        interview file is looked for in the folder that the file is in
        now."""

        folder = self.path.resolve().parent
        return tuple(
            str(folder / path) if inside else path
            for inside, path in self._connection.execute(
                "SELECT in_study, path FROM recording_files ORDER BY ordinal"
            )
        )


def summarize(path: str | Path, secret: StudySecret) -> Summary:
    """Reads from the interview file at `path` what a list of interviews
    shows about it. A file of an earlier schema is converted first;
    nothing else is changed.

    Raises what `database.open` raises, and database.StorageError also if
    the file holds no interview or is damaged."""

    store = InterviewStore.open(path, secret)
    try:
        details = store.details()
        [revision] = store._connection.execute("SELECT revision FROM document").fetchone()
        return Summary(details, details.exported_revision == revision, store.recording_files())
    except sqlite3.Error as error:
        raise database.unusable(error) from error
    finally:
        store.close()


_DETAILS = ", ".join(field.name for field in fields(Details))


def _held(row):
    """Returns `row`, the one row of a table. Raises database.StorageError
    if it is None: the file holds no interview."""

    if row is None:
        raise database.StorageError(t("interview.empty"))
    return row


def _start(
    connection: sqlite3.Connection, machine: Transcript, details: Details, table: SpeechTable | None
) -> None:
    """Makes `machine` the stored machine transcript and the interview,
    `details` the stored details and `table` the stored table of the
    speech model, in place of what the file holds."""

    connection.execute("DELETE FROM turns")
    connection.execute("DELETE FROM speech_table")
    if table is not None:
        connection.execute(
            "INSERT INTO speech_table VALUES (1, ?, ?, ?, ?, ?, ?, ?)",
            (
                table.model,
                json.dumps(table.pieces, ensure_ascii=False),
                table.blank,
                table.frame_seconds,
                table.floor,
                len(table),
                table.content(),
            ),
        )
    connection.execute("INSERT OR REPLACE INTO interview VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)", astuple(details))
    connection.execute(
        "INSERT OR REPLACE INTO machine_transcript VALUES (1, ?)",
        (zlib.compress(json.dumps(_as_json(machine)).encode("utf-8")),),
    )
    _write(connection, Interview(transcript=machine), machine.turns, None)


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
        "INSERT INTO words VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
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


def _from_10(connection: sqlite3.Connection) -> None:
    """Schema 10 kept the interview's guide and notes, a key archive and a
    revision nobody read. Schema 11 keeps the interview's name (it used to
    be read out of the recording's file name), the tab it was left on, and
    what was saved of it for others."""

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


def _from_11(connection: sqlite3.Connection) -> None:
    """Schema 11 kept the name of the recording's first file, which nothing
    read, and the places of the recording's files as JSON in the table
    `meta`. Schema 12 keeps the places in a table of their own."""

    connection.execute("ALTER TABLE interview DROP COLUMN recording")
    connection.execute(
        """
        CREATE TABLE recording_files (
            ordinal  INTEGER PRIMARY KEY,
            in_study INTEGER NOT NULL,
            path     TEXT NOT NULL
        )
        """
    )
    row = connection.execute("SELECT value FROM meta WHERE key = 'recording_files'").fetchone()
    for ordinal, place in enumerate(json.loads(row[0]) if row else ()):
        inside = "in_study" in place
        connection.execute(
            "INSERT INTO recording_files VALUES (?, ?, ?)",
            (ordinal, inside, place["in_study" if inside else "elsewhere"]),
        )
    connection.execute("DELETE FROM meta WHERE key = 'recording_files'")


def _from_12(connection: sqlite3.Connection) -> None:
    """Schema 12 kept, with every word, the other wordings that the speech
    model considered for it. Schema 13 keeps the table of the speech model
    in their place, from which the other wordings are computed. An
    interview of schema 12 has no table, so it has no other wordings
    until it is transcribed again."""

    connection.execute("ALTER TABLE words DROP COLUMN alternatives")
    row = connection.execute("SELECT content FROM machine_transcript").fetchone()
    if row is not None:
        machine = json.loads(zlib.decompress(row[0]))
        for turn in machine["turns"]:
            # The other wordings were the last of the eight fields of a word.
            turn["words"] = [word[:7] for word in turn["words"]]
        connection.execute(
            "UPDATE machine_transcript SET content = ?",
            (zlib.compress(json.dumps(machine).encode("utf-8")),),
        )
    connection.execute(
        """
        CREATE TABLE speech_table (
            id            INTEGER PRIMARY KEY CHECK (id = 1),
            model         TEXT NOT NULL,
            pieces        TEXT NOT NULL,
            blank         INTEGER NOT NULL,
            frame_seconds REAL NOT NULL,
            floor         REAL NOT NULL,
            frames        INTEGER NOT NULL,
            content       BLOB NOT NULL
        )
        """
    )


MIGRATIONS = {10: _from_10, 11: _from_11, 12: _from_12}

FORMAT = database.Format(SCHEMA_VERSION, SCHEMA, MIGRATIONS)


def _word(word_id, text, start, end, confidence, author, origin) -> Word:
    """A word from its stored fields, the last as JSON gave it."""

    return Word(word_id, text, start, end, confidence, Author(author), tuple(origin))


def _as_json(transcript: Transcript) -> dict:
    return {
        "next_word_id": transcript.next_word_id,
        "next_turn_id": transcript.next_turn_id,
        "turns": [
            {
                "id": turn.id,
                "speaker": turn.speaker,
                "words": [
                    [word.id, word.text, word.start, word.end, word.confidence, word.author.value, word.origin]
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
