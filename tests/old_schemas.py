"""The schemas of the files as earlier versions of the program made them,
word for word: what the tests of the conversions build their old files from.

A schema is added here when it stops being the current one, and is never
changed afterwards."""

# Interview file, schema 10 (the first whose files are converted).
INTERVIEW_10 = """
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

# Interview file, schema 11.
INTERVIEW_11 = """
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

# Interview file, schema 12.
INTERVIEW_12 = """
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

# Study file, schema 3 (the first whose files are converted).
STUDY_3 = """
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

# Study file, schema 4.
STUDY_4 = """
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
