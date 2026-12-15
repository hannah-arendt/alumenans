"""The interview file: where one interview is kept.

One encrypted file per interview, in the study folder. It holds the
transcript as transcription returned it, written once and never changed,
and the interview as it stands now: the transcript and what the person
decided about it. A change rewrites the rows of the turns it touched and
the decisions that differ, in one transaction. Beside that it holds what
the person wrote about the interview, and the anonymization key under its
password.

A file made by another version of the program is refused: there is no
conversion between versions.
"""

from __future__ import annotations

import json
import re
import zlib
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

# The SQLCipher driver under the stdlib name: its exceptions are its own.
from sqlcipher3 import dbapi2 as sqlite3

from alumenans.document.interview import (
    Apart,
    Dismissal,
    Entity,
    Interview,
    Masked,
    Mention,
    SpeakerName,
    Visible,
)
from alumenans.document.transcript import Author, Transcript, Turn, Word, changed_turns
from alumenans.i18n import t
from alumenans.interview_name import parse_interview_name
from alumenans.storage import cipher
from alumenans.storage.cipher import StudySecret

# Two-part on purpose: the study file (".study.alumenans") shares the folder,
# and no recording name can turn into it.
INTERVIEW_SUFFIX = ".interview.alumenans"
SCHEMA_VERSION = 10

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
    next_entity_id   INTEGER NOT NULL,
    -- The revision at which no finding was left undecided, for the list of
    -- interviews. Nothing else reads it.
    settled_revision INTEGER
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
    id        INTEGER PRIMARY KEY CHECK (id = 1),
    recording TEXT NOT NULL,  -- the recording's file name
    duration  REAL NOT NULL,
    guide     TEXT NOT NULL,
    notes     TEXT NOT NULL,
    language  TEXT NOT NULL   -- the code of the language it is recorded in
);

-- The decisions. Their words and turns are checked when the interview is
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
-- kind of proofreading flag, or to personal data.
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

-- The anonymization key, only as the password-protected archive that was
-- also saved to disk: this file is passed to colleagues, and a readable key
-- in it would undo the anonymization. One row.
CREATE TABLE key_archive (
    id      INTEGER PRIMARY KEY CHECK (id = 1),
    content BLOB NOT NULL,
    entries INTEGER NOT NULL
);
"""


class InterviewFileError(RuntimeError):
    """The interview file can't be used; the text is for the person."""


@dataclass(frozen=True)
class Details:
    """What is known about an interview besides its transcript."""

    recording: str = ""
    duration: float = 0.0
    guide: str = ""
    notes: str = ""
    # The code of the language of the study it was made in. An interview
    # file travels alone, so it says its language itself.
    language: str = ""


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
            elif _schema_version(connection) != str(SCHEMA_VERSION):
                raise InterviewFileError(t("project.other_version"))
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
        interview and the details that the file held.
        A key archive stays: it may be the key to a text already sent out."""

        connection = self.connect()
        with connection:
            connection.execute("DELETE FROM turns")
            connection.execute("DELETE FROM document")
            connection.execute(
                "INSERT OR REPLACE INTO interview VALUES (1, ?, ?, ?, ?, ?)",
                (
                    details.recording,
                    details.duration,
                    details.guide,
                    details.notes,
                    details.language,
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
                Dismissal((first, last), of)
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

        Only the turns and the kinds of decision that differ are rewritten.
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
        row = self.connect().execute(
            "SELECT recording, duration, guide, notes, language FROM interview"
        ).fetchone()
        return None if row is None else Details(*row)

    def remember_recording(self, files) -> None:
        """Where the recording's files are on this computer. A recording need
        not be in the study's folder, and the interview has to find it again
        to be listened to. Kept beside the schema's version, as a fact that a
        file may lack: nothing depends on it."""

        connection = self.connect()
        with connection:
            connection.execute(
                "INSERT OR REPLACE INTO meta VALUES ('recording_files', ?)",
                (json.dumps([str(file) for file in files]),),
            )

    def save_context(self, guide: str, notes: str) -> None:
        """What the person wrote for this interview: its guide and notes."""

        connection = self.connect()
        with connection:
            connection.execute("UPDATE interview SET guide = ?, notes = ?", (guide, notes))

    def save_key_archive(self, content: bytes, entries: int) -> None:
        connection = self.connect()
        with connection:
            connection.execute(
                "INSERT OR REPLACE INTO key_archive VALUES (1, ?, ?)", (content, entries)
            )

    def key_archive(self) -> bytes | None:
        row = self.connect().execute("SELECT content FROM key_archive").fetchone()
        return None if row is None else bytes(row[0])

    @staticmethod
    def _write(
        connection: sqlite3.Connection, interview: Interview, turns, previous: Interview | None
    ) -> None:
        """Inserts `turns`, which the file doesn't hold, and makes the order
        of turns, the counters and the decisions those of `interview`. Of
        the decisions, those that `previous` has the same are left alone."""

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
        # Not REPLACE: the row's other column has to survive.
        connection.execute(
            "INSERT INTO document (id, revision, next_word_id, next_turn_id, next_entity_id)"
            " VALUES (1, ?1, ?2, ?3, ?4) ON CONFLICT (id) DO UPDATE SET"
            " revision = ?1, next_word_id = ?2, next_turn_id = ?3, next_entity_id = ?4",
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
                "dismissals", [(*dismissal.span, dismissal.of) for dismissal in interview.dismissals]
            )
        if differs("topics"):
            rewrite("topic_marks", list(interview.topics.items()))


_UNSAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def interview_stem(media_path: str | Path) -> str:
    """The name of an interview's files, from the name of its recording.

    An interview that was interrupted lies in two recordings, numbered 1
    and 2. It was one conversation, so both give the same name."""

    media = Path(media_path).expanduser()
    parsed = parse_interview_name(media)
    if parsed.recognised:
        pieces = (parsed.study, parsed.interviewer, parsed.number, parsed.respondent)
        stem = "-".join(piece for piece in pieces if piece)
    else:
        stem = media.stem
    return _UNSAFE_NAME.sub("_", stem).strip(" .") or "interview"


def interview_path_for(media_path: str | Path, folder: str | Path) -> Path:
    """The interview file for a recording. It lives in the study folder and
    not beside the recording, which is deleted once the interview has been
    processed."""

    return Path(folder).expanduser() / f"{interview_stem(media_path)}{INTERVIEW_SUFFIX}"


def summaries(folder: str | Path, secret: StudySecret, language: str) -> tuple[list[dict], list[dict]]:
    """The interviews in the folder of a study in this language, and the
    interview files that can't be read, each with its `name` and the
    `error`. An interview in another language is one of those.

    An unreadable file is reported and not left out: it may be someone's
    whole interview."""

    home = Path(folder).expanduser()
    found = []
    unreadable = []
    for item in sorted(home.iterdir()) if home.is_dir() else ():
        if not item.name.endswith(INTERVIEW_SUFFIX):
            continue
        try:
            summary = summarize(item, secret)
            if summary is not None and summary["language"] != language:
                raise InterviewFileError(t("project.other_language"))
        except (cipher.CipherError, InterviewFileError) as error:
            unreadable.append({"name": item.name, "error": str(error)})
            continue
        if summary is not None:
            found.append(summary)
    return found, unreadable


def summarize(path: str | Path, secret: StudySecret) -> dict | None:
    """What the list of interviews shows about one existing file, read
    without changing it. None for a file that holds no interview yet.

    Raises cipher.CipherError for a file this study's password does not
    open, and InterviewFileError for one made by another version."""

    with closing(cipher.connect(path, secret, read_only=True)) as connection:
        if _schema_version(connection) != str(SCHEMA_VERSION):
            raise InterviewFileError(t("project.other_version"))
        details = connection.execute("SELECT recording, duration, language FROM interview").fetchone()
        if details is None:
            return None
        turns, edited, key_entries = connection.execute(
            "SELECT (SELECT count(*) FROM turns),"
            # Turns in which a person typed something.
            " (SELECT count(DISTINCT turn_id) FROM words WHERE author = ?),"
            " (SELECT coalesce(sum(entries), 0) FROM key_archive)",
            (Author.HUMAN.value,),
        ).fetchone()
        return {
            "path": str(path),
            "recording": details[0],
            "duration": details[1],
            "language": details[2],
            "turns": turns,
            "edited": edited,
            "key_entries": key_entries,
            "recording_files": _recording_files(connection),
        }


def _recording_files(connection: sqlite3.Connection) -> list[str]:
    """Where the recording was when it was last used with the interview."""

    row = connection.execute("SELECT value FROM meta WHERE key = 'recording_files'").fetchone()
    return [] if row is None else json.loads(row[0])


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
