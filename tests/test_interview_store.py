"""The interview file: the interview goes in and comes out unchanged."""

import json
import random
import shutil
import tempfile
import unittest
import zlib
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np
from sqlcipher3 import dbapi2

from alumenans import i18n
from alumenans.document import editing
from alumenans.document.interview import (
    Hint,
    Interview,
    Masked,
    Visible,
    add_entity,
    add_mentions,
    dismiss,
    follow,
    join_entities,
    keep_apart,
    name_speaker,
    remove_mention,
    rename,
    retext,
    set_decision,
    set_speaker,
    set_topic,
    validate,
)
from alumenans.document.speech_table import SpeechTable
from alumenans.document.transcript import from_machine_turns
from alumenans.storage import cipher, database
from alumenans.storage.cipher import StudySecret
from alumenans.storage.database import StorageError
from alumenans.storage.interview_store import (
    FORMAT,
    SCHEMA_VERSION,
    Details,
    InterviewStore,
    Summary,
    summarize,
)
from tests.old_schemas import INTERVIEW_10, INTERVIEW_11, INTERVIEW_12

TABLES = (
    "SELECT name, group_concat(column) FROM (SELECT m.name AS name, p.name AS column"
    " FROM sqlite_master m, pragma_table_info(m.name) p WHERE m.type = 'table' ORDER BY m.name, p.cid)"
    " GROUP BY name"
)


def setUpModule():
    i18n.set_language("en", persist=False)


def speech_table(probability: float) -> SpeechTable:
    """Returns a table of two frames, in which the second frame gives its
    first piece this probability."""

    rows = np.log(np.asarray([[0.98, 0.01, 0.01], [1 - probability - 0.01, probability, 0.01]], dtype=np.float32))
    return SpeechTable.of(
        [rows], model="a-speech-model", pieces=("<blk>", " a", "ё"), blank=0, frame_seconds=0.04
    )


def machine_transcript():
    def turn(speaker, text, start):
        return {
            "speaker": speaker,
            "words": [
                {
                    "text": word, "start": start + index, "end": start + index + 0.8,
                    "confidence": 0.9,
                }
                for index, word in enumerate(text.split())
            ],
        }

    return from_machine_turns(
        [
            turn(1, "Привет, как дела?", 0.0),
            turn(2, "Хорошо. А у тебя?", 10.0),
            turn(1, "Тоже неплохо, спасибо.", 20.0),
        ]
    )


DETAILS = Details(31.5, "ru", "Anna, the second talk")


class InterviewStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name, "recording.interview.alumenans")
        self.secret = StudySecret(b"s" * 16, b"k" * 32)
        self.store = None

    def tearDown(self):
        if self.store is not None:
            self.store.close()
        self.temporary.cleanup()

    def create(self, machine):
        self.store = InterviewStore.create(self.path, self.secret, machine, DETAILS)
        return self.store

    def reopened(self):
        self.store.close()
        self.store = InterviewStore.open(self.path, self.secret)
        return self.store

    def test_a_file_that_holds_no_interview_is_refused(self):
        database.create(self.path, self.secret, FORMAT, lambda connection: None).close()
        self.store = InterviewStore.open(self.path, self.secret)
        for read in (self.store.load, self.store.machine, self.store.details):
            with self.assertRaisesRegex(StorageError, "holds no interview"):
                read()
        with self.assertRaisesRegex(StorageError, "holds no interview"):
            summarize(self.path, self.secret)

    def test_a_transcription_reads_back_as_it_was(self):
        machine = machine_transcript()
        self.create(machine)
        store = self.reopened()
        self.assertEqual(store.load(), Interview(transcript=machine))
        self.assertEqual(store.machine(), machine)

    def test_an_edit_is_saved_and_the_machine_transcript_is_not_touched(self):
        machine = machine_transcript()
        self.create(machine)
        start = Interview(transcript=machine)
        edited = retext(start, 2, "Хорошо. А как у тебя дела?")
        self.store.save(edited, start)
        store = self.reopened()
        self.assertEqual(store.load(), edited)
        self.assertEqual(store.machine(), machine)

    def test_only_the_changed_turns_are_rewritten(self):
        machine = machine_transcript()
        self.create(machine)
        connection = self.store._connection
        start = Interview(transcript=machine)
        edited = retext(start, 2, "Хорошо.")
        before = connection.total_changes
        self.store.save(edited, start)
        # One turn deleted with its 4 words and written back with 1, the
        # order of 3 turns, the counters.
        self.assertEqual(connection.total_changes - before, 1 + 4 + 1 + 1 + 3 + 1)

    def test_going_back_to_an_earlier_version_is_a_save_too(self):
        machine = machine_transcript()
        self.create(machine)
        start = Interview(transcript=machine)
        edited = follow(start, *editing.split_turn(machine, 2, 2))
        self.store.save(edited, start)
        self.store.save(start, edited)
        self.assertEqual(self.reopened().load(), start)

    def test_any_run_of_edits_reads_back(self):
        texts = ["да", "нет, не так", "ну — вот", "Қазақстанда были", ""]
        self.create(machine_transcript())
        for seed in range(10):
            dice = random.Random(seed)
            current = Interview(transcript=machine_transcript())
            self.store.restart(current.transcript, DETAILS)
            for _ in range(60):
                turn = dice.choice(current.transcript.turns)
                word = dice.choice(turn.words).id
                entities = sorted(current.entities) or [0]
                action = dice.choice(
                    [
                        lambda: retext(current, turn.id, turn.text + " " + dice.choice(texts)),
                        lambda: retext(current, turn.id, dice.choice(texts)),
                        lambda: follow(
                            current,
                            *editing.split_turn(current.transcript, turn.id, dice.randrange(len(turn.words) + 1)),
                        ),
                        lambda: follow(current, *editing.merge_turns(current.transcript, turn.id)),
                        lambda: set_speaker(current, turn.id, dice.randint(1, 3)),
                        lambda: add_entity(current, [(word, word)], "person", Masked(dice.choice(texts))),
                        lambda: add_entity(current, [], "person", Visible(), speakers=[turn.speaker]),
                        lambda: join_entities(current, dice.choice(entities), dice.choice(entities)),
                        lambda: set_decision(current, dice.choice(entities), Masked(dice.choice(texts))),
                        lambda: set_decision(current, dice.choice(entities), Visible()),
                        lambda: rename(current, dice.choice(entities), dice.choice(texts)),
                        lambda: remove_mention(current, (word, word)),
                        lambda: keep_apart(current, dice.choice(entities), [(word, word)]),
                        lambda: keep_apart(current, dice.choice(entities), speakers=[turn.speaker]),
                        lambda: dismiss(current, [(word, word)], dice.choice([Hint.PROOFREADING, Hint.PERSONAL_DATA])),
                        lambda: set_topic(current, turn.id, dice.choice(texts)),
                        lambda: name_speaker(current, turn.speaker, dice.choice(texts)),
                    ]
                )
                try:
                    after = action()
                except Exception:
                    continue  # a change the interview refuses
                if not after.transcript.turns:
                    continue
                self.store.save(after, current)
                current = after
            validate(current)
            self.assertEqual(self.reopened().load(), current, seed)

    def test_a_fresh_transcription_replaces_the_previous_one(self):
        machine = machine_transcript()
        self.create(machine)
        start = Interview(transcript=machine)
        edited = add_entity(retext(start, 1, "Здравствуйте."), [(4, 4)], "person", Masked("Персона 1"))
        edited = set_topic(dismiss(edited, [(5, 5)], Hint.PROOFREADING), 2, "Work")
        edited = name_speaker(edited, 1, "Anna")
        self.store.save(edited, start)
        self.store.restart(machine, replace(DETAILS, name="Anna, transcribed again"))
        store = self.reopened()
        self.assertEqual(store.load(), start)
        self.assertEqual(store.details().name, "Anna, transcribed again")

    def test_the_table_of_the_speech_model_is_kept_beside_the_transcript(self):
        self.create(machine_transcript())
        self.assertIsNone(self.store.speech_table())

        self.store.restart(machine_transcript(), DETAILS, speech_table(0.7))
        kept = self.reopened().speech_table()
        self.assertEqual(
            (kept.model, kept.pieces, kept.blank, kept.frame_seconds, kept.floor, len(kept)),
            ("a-speech-model", ("<blk>", " a", "ё"), 0, 0.04, -9.0, 2),
        )
        self.assertEqual(kept.frames(0, 2), speech_table(0.7).frames(0, 2))

        # A new transcription replaces the table together with the transcript.
        self.store.restart(machine_transcript(), DETAILS, speech_table(0.6))
        self.assertEqual(self.reopened().speech_table().frames(0, 2), speech_table(0.6).frames(0, 2))
        self.store.restart(machine_transcript(), DETAILS)
        self.assertIsNone(self.reopened().speech_table())

    def test_a_new_file_can_have_its_table_from_the_start(self):
        self.store = InterviewStore.create(self.path, self.secret, machine_transcript(), DETAILS, speech_table(0.7))
        self.assertEqual(self.reopened().speech_table().frames(0, 2), speech_table(0.7).frames(0, 2))

    def test_a_file_of_a_schema_nobody_can_convert_is_refused(self):
        for version in ("1", str(SCHEMA_VERSION + 1), "new"):
            with self.subTest(version=version):
                self.path.unlink(missing_ok=True)
                other = cipher.create(self.path, self.secret)
                other.executescript(
                    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                    f"INSERT INTO meta VALUES ('schema', '{version}');"
                )
                other.close()
                with self.assertRaisesRegex(StorageError, "another version"):
                    InterviewStore.open(self.path, self.secret)
                with self.assertRaisesRegex(StorageError, "another version"):
                    summarize(self.path, self.secret)

    # -- beside the transcript -------------------------------------------------

    def test_the_details_read_back_and_what_the_user_changes_of_them(self):
        self.create(machine_transcript())
        self.assertEqual(self.reopened().details(), DETAILS)
        self.store.set_name("Anna")
        self.store.set_stage("anonymization")
        self.store.set_export_name("Interview 3")
        self.store.remember_export(7, "Interview 3-anonymized.txt")
        details = self.reopened().details()
        self.assertGreater(details.exported_at, 0)
        self.assertEqual(
            details,
            Details(
                31.5, "ru", "Anna", "anonymization", "Interview 3",
                7, details.exported_at, "Interview 3-anonymized.txt",
            ),
        )

    def test_the_annotations_read_back(self):
        machine = machine_transcript()
        self.create(machine)
        start = Interview(transcript=machine)
        annotated = add_entity(start, [(1, 1), (4, 4)], "person", Masked("Персона 1"))
        annotated = add_entity(annotated, [(6, 7)], "place:city", Visible())
        annotated = rename(keep_apart(annotated, 1, [(4, 4)]), 2, "The town")
        annotated = dismiss(annotated, [(2, 3)], Hint.PROOFREADING)
        annotated = dismiss(annotated, [(2, 3), (9, 9)], Hint.PERSONAL_DATA)
        annotated = set_topic(set_topic(annotated, 2, ""), 3, "Work")
        annotated = add_mentions(name_speaker(annotated, 2, "Maria"), [], 1, speakers=[2])
        annotated = name_speaker(keep_apart(annotated, 1, speakers=[2]), 1, "Anna")
        annotated = add_mentions(annotated, [], 1, speakers=[1])
        self.assertEqual((len(annotated.aparts), annotated.speakers[2].apart), (1, {1}))
        validate(annotated)
        self.store.save(annotated, start)
        self.assertEqual(self.reopened().load(), annotated)

    def test_only_the_annotations_that_differ_are_rewritten(self):
        machine = machine_transcript()
        self.create(machine)
        start = Interview(transcript=machine)
        annotated = add_entity(start, [(1, 1), (4, 4)], "person", Masked("Персона 1"))
        self.store.save(annotated, start)
        connection = self.store._connection
        before = connection.total_changes
        self.store.save(dismiss(annotated, [(2, 3)], Hint.PROOFREADING), annotated)
        # The order of 3 turns, the counters, one dismissal.
        self.assertEqual(connection.total_changes - before, 3 + 1 + 1)

    def test_the_summary_for_the_list_of_interviews(self):
        machine = machine_transcript()
        self.create(machine)
        start = Interview(transcript=machine)
        edited = retext(start, 2, "Хорошо. А у вас как?")
        self.store.save(edited, start)
        # The file is summarized while it is open, as the open interview's is.
        # A file that was never told where its recording is knows of none.
        self.assertEqual(summarize(self.path, self.secret).recording_files, ())
        self.store.remember_recording([Path("elsewhere", "recording.mp3")])
        # Starting anew from another transcription keeps it: it is of the same recording.
        self.store.restart(machine, DETAILS)
        self.store.save(edited, start)
        self.store.set_export_name("Interview 3")
        self.store.remember_export(edited.revision, "Interview 3-anonymized.txt")
        summary = summarize(self.path, self.secret)
        self.assertEqual(
            summary,
            Summary(
                replace(
                    DETAILS,
                    export_name="Interview 3",
                    exported_revision=edited.revision,
                    exported_at=summary.details.exported_at,
                    exported_file="Interview 3-anonymized.txt",
                ),
                True,
                (str(Path("elsewhere", "recording.mp3").resolve()),),
            ),
        )
        self.assertIsNotNone(summary.details.exported_at)
        # The text that was saved is of an interview that has changed since.
        self.store.save(retext(edited, 1, "Привет."), edited)
        self.assertFalse(summarize(self.path, self.secret).exported)
        with self.assertRaises(cipher.WrongPassword):
            summarize(self.path, StudySecret(b"s" * 16, b"x" * 32))

    def test_a_damaged_file_cannot_be_summarized_and_the_message_says_why(self):
        self.create(machine_transcript())
        damage = dbapi2.DatabaseError("database disk image is malformed")
        with patch.object(InterviewStore, "details", side_effect=damage):
            with self.assertRaisesRegex(StorageError, "malformed"):
                summarize(self.path, self.secret)

    def test_a_recording_in_the_study_folder_moves_with_it_and_one_elsewhere_does_not(self):
        home = Path(self.temporary.name).resolve()
        self.create(machine_transcript())
        self.store.remember_recording([home / "parts" / "one.mp3", home.parent / "two.mp3"])
        self.store.close()
        self.assertEqual(
            summarize(self.path, self.secret).recording_files,
            (str(home / "parts" / "one.mp3"), str(home.parent / "two.mp3")),
        )
        with tempfile.TemporaryDirectory() as other:
            moved = Path(other).resolve() / self.path.name
            shutil.copy(self.path, moved)
            self.assertEqual(
                summarize(moved, self.secret).recording_files,
                (str(moved.parent / "parts" / "one.mp3"), str(home.parent / "two.mp3")),
            )

    def test_a_file_that_cannot_be_converted_is_an_interview_file_that_cannot_be_opened(self):
        self.create(machine_transcript())
        self.store.close()
        with patch("alumenans.storage.database._convert", side_effect=dbapi2.OperationalError("readonly")):
            with self.assertRaisesRegex(StorageError, "readonly"):
                InterviewStore.open(self.path, self.secret)

    def test_another_password_is_refused(self):
        self.create(machine_transcript())
        self.store.close()
        with self.assertRaises(cipher.WrongPassword):
            InterviewStore.open(self.path, StudySecret(b"s" * 16, b"x" * 32))


# The machine transcript as the schemas up to 12 stored it: a word had its
# other wordings as its eighth field.
OLD_MACHINE = zlib.compress(
    json.dumps(
        {
            "next_word_id": 3,
            "next_turn_id": 2,
            "turns": [
                {
                    "id": 1,
                    "speaker": 1,
                    "words": [
                        [1, "Hello,", 0.0, 0.8, 0.9, "speech_model", [1], []],
                        [2, "Maria.", 1.0, 1.8, 0.9, "speech_model", [2], [["Mary", 0.3]]],
                    ],
                }
            ],
        }
    ).encode("utf-8")
)


class ConversionTests(unittest.TestCase):
    """A file of an earlier schema is brought to this one when it is opened."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name, "Study_AB_3_Anna.interview.alumenans")
        self.secret = StudySecret(b"s" * 16, b"k" * 32)

    def schema_10(self, recording="/audio/Study_AB_3_Anna.m4a"):
        """A file as schema 10 had it, row by row: two turns, one of them
        typed in, a masked person, a topic mark and a speaker's name."""

        old = cipher.create(self.path, self.secret)
        old.executescript(INTERVIEW_10)
        old.executescript(
            """
            INSERT INTO meta VALUES ('schema', '10');
            INSERT INTO interview VALUES (1, 'Study_AB_3_Anna.m4a', 31.5, 'A guide.', 'Notes.', 'ru');
            INSERT INTO key_archive VALUES (1, x'00', 3);
            INSERT INTO document VALUES (1, 4, 6, 3, 2, 3);
            INSERT INTO turns VALUES (1, 0, 1), (2, 1, 2);
            INSERT INTO words VALUES
                (5, 1, 0, 'Hello,', 0.0, 0.8, NULL, 'human', '[1]', '[]'),
                (2, 1, 1, 'Maria.', 1.0, 1.8, 0.9, 'speech_model', '[2]', '[["Mary", 0.3]]'),
                (3, 2, 0, 'Good', 10.0, 10.8, 0.9, 'speech_model', '[3]', '[]'),
                (4, 2, 1, 'day.', 11.0, 11.8, 0.9, 'speech_model', '[4]', '[]');
            INSERT INTO entities VALUES (1, 'person', 1, 'Person A', NULL);
            INSERT INTO mentions VALUES (2, 2, 1);
            INSERT INTO topic_marks VALUES (2, 'Work');
            INSERT INTO speakers VALUES (1, 'Anna', NULL, '[]');
            """
        )
        old.execute("INSERT INTO meta VALUES ('recording_files', ?)", (json.dumps([recording]),))
        old.execute("INSERT INTO machine_transcript VALUES (1, ?)", (OLD_MACHINE,))
        old.commit()
        old.close()

    def test_a_file_of_schema_10_opens_with_its_interview(self):
        self.schema_10()
        store = InterviewStore.open(self.path, self.secret)
        self.addCleanup(store.close)
        interview = store.load()
        validate(interview)
        self.assertEqual([turn.text for turn in interview.transcript.turns], ["Hello, Maria.", "Good day."])
        self.assertEqual(interview.revision, 4)
        self.assertEqual(interview.entities[1].decision, Masked("Person A"))
        self.assertEqual([mention.span for mention in interview.mentions], [(2, 2)])
        self.assertEqual(interview.topics, {2: "Work"})
        self.assertEqual(interview.speakers[1].name, "Anna")
        # The name used to be read from the recording's; nothing else is new.
        self.assertEqual(store.details(), Details(31.5, "ru", "Study_AB_3_Anna"))
        self.assert_tables_of_a_new_file(store)
        # And it is a file of this schema from then on: it can be worked on.
        store.save(retext(interview, 2, "Good."), interview)
        self.assertEqual(store.load().transcript.turns[1].text, "Good.")

    def test_the_list_of_interviews_converts_it_too(self):
        self.schema_10()
        summary = summarize(self.path, self.secret)
        self.assertEqual(summary.details.name, "Study_AB_3_Anna")
        self.assertEqual(summary.details.stage, "proofreading")
        # Its recording was not beside it: it is where it was said to be.
        self.assertEqual(summary.recording_files, ("/audio/Study_AB_3_Anna.m4a",))

    def test_a_recording_beside_a_file_of_schema_10_is_in_the_study_folder_from_then_on(self):
        # Wherever the folder was when the path was written, on whatever system.
        Path(self.temporary.name, "Study_AB_3_Anna.m4a").touch()
        self.schema_10("C:\\study\\Study_AB_3_Anna.m4a")
        self.assertEqual(
            summarize(self.path, self.secret).recording_files,
            (str(Path(self.temporary.name).resolve() / "Study_AB_3_Anna.m4a"),),
        )

    def test_a_file_without_an_interview_converts_and_is_refused_as_such(self):
        old = cipher.create(self.path, self.secret)
        old.executescript(INTERVIEW_10)
        old.execute("INSERT INTO meta VALUES ('schema', '10')")
        old.commit()
        old.close()
        with self.assertRaisesRegex(StorageError, "holds no interview"):
            summarize(self.path, self.secret)
        with closing(cipher.open(self.path, self.secret)) as connection:
            self.assertEqual(connection.execute("SELECT value FROM meta").fetchall(), [(str(SCHEMA_VERSION),)])

    def schema_11(self, places):
        """A file as schema 11 had it: one turn, a name for export, and
        the places of the recording's files as JSON beside the version."""

        old = cipher.create(self.path, self.secret)
        old.executescript(INTERVIEW_11)
        old.executescript(
            """
            INSERT INTO meta VALUES ('schema', '11');
            INSERT INTO interview VALUES
                (1, 'one.m4a', 31.5, 'ru', 'Anna', 'anonymization', 'Interview 3', 4, 100.0, 'Interview 3-anonymized.txt');
            INSERT INTO document VALUES (1, 4, 3, 2, 2);
            INSERT INTO turns VALUES (1, 0, 1);
            INSERT INTO words VALUES
                (1, 1, 0, 'Hello,', 0.0, 0.8, 0.9, 'speech_model', '[1]', '[]'),
                (2, 1, 1, 'Maria.', 1.0, 1.8, 0.9, 'speech_model', '[2]', '[]');
            INSERT INTO entities VALUES (1, 'person', 1, NULL, NULL);
            INSERT INTO mentions VALUES (2, 2, 1);
            """
        )
        if places is not None:
            old.execute("INSERT INTO meta VALUES ('recording_files', ?)", (json.dumps(places),))
        old.execute("INSERT INTO machine_transcript VALUES (1, ?)", (OLD_MACHINE,))
        old.commit()
        old.close()

    def test_a_file_of_schema_11_opens_with_its_interview_and_its_recording(self):
        self.schema_11([{"in_study": "parts/one.m4a"}, {"elsewhere": "/audio/two.m4a"}])
        store = InterviewStore.open(self.path, self.secret)
        self.addCleanup(store.close)
        interview = store.load()
        validate(interview)
        self.assertEqual([turn.text for turn in interview.transcript.turns], ["Hello, Maria."])
        self.assertEqual([mention.span for mention in interview.mentions], [(2, 2)])
        self.assertEqual(
            store.details(),
            Details(31.5, "ru", "Anna", "anonymization", "Interview 3", 4, 100.0, "Interview 3-anonymized.txt"),
        )
        home = Path(self.temporary.name).resolve()
        self.assertEqual(store.recording_files(), (str(home / "parts" / "one.m4a"), "/audio/two.m4a"))
        self.assert_tables_of_a_new_file(store)
        # And it is a file of this schema from then on: it can be worked on.
        store.remember_recording([home / "one.m4a"])
        self.assertEqual(summarize(self.path, self.secret), Summary(store.details(), True, (str(home / "one.m4a"),)))

    def test_a_file_of_schema_11_that_knows_of_no_recording_converts(self):
        self.schema_11(None)
        self.assertEqual(summarize(self.path, self.secret).recording_files, ())

    def test_a_file_of_schema_12_opens_without_its_other_wordings_and_without_a_table(self):
        old = cipher.create(self.path, self.secret)
        old.executescript(INTERVIEW_12)
        old.executescript(
            """
            INSERT INTO meta VALUES ('schema', '12');
            INSERT INTO interview VALUES (1, 31.5, 'ru', 'Anna', 'proofreading', '', NULL, NULL, NULL);
            INSERT INTO document VALUES (1, 4, 3, 2, 2);
            INSERT INTO turns VALUES (1, 0, 1);
            INSERT INTO words VALUES
                (1, 1, 0, 'Hello,', 0.0, 0.8, 0.9, 'speech_model', '[1]', '[]'),
                (2, 1, 1, 'Maria.', 1.0, 1.8, 0.9, 'speech_model', '[2]', '[["Mary", 0.3]]');
            """
        )
        old.execute("INSERT INTO machine_transcript VALUES (1, ?)", (OLD_MACHINE,))
        old.commit()
        old.close()

        store = InterviewStore.open(self.path, self.secret)
        self.addCleanup(store.close)
        interview = store.load()
        validate(interview)
        self.assertEqual([turn.text for turn in interview.transcript.turns], ["Hello, Maria."])
        self.assertEqual(interview.transcript.turns[0].words[1].confidence, 0.9)
        self.assertEqual(store.machine().turns, interview.transcript.turns)
        self.assertIsNone(store.speech_table())
        self.assert_tables_of_a_new_file(store)

    def assert_tables_of_a_new_file(self, store):
        fresh = InterviewStore.create(
            Path(self.temporary.name, "fresh.interview.alumenans"), self.secret, machine_transcript(), DETAILS
        )
        self.addCleanup(fresh.close)
        self.assertEqual(set(store._connection.execute(TABLES)), set(fresh._connection.execute(TABLES)))


if __name__ == "__main__":
    unittest.main()
