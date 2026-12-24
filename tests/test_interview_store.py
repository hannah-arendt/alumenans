"""The interview file: the interview goes in and comes out unchanged."""

import json
import random
import shutil
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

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
from alumenans.document.transcript import from_machine_turns
from alumenans.storage.cipher import StudySecret
from alumenans.storage.study_store import STUDY_FILE_NAME
from tests.old_schemas import INTERVIEW_10
from alumenans.storage import cipher
from alumenans.storage.interview_store import (
    Details,
    InterviewFileError,
    SCHEMA_VERSION,
    InterviewStore,
    interview_path_for,
    new_interview_path,
    Summary,
    summaries,
    summarize,
)


def setUpModule():
    i18n.set_language("en", persist=False)


def machine_transcript():
    def turn(speaker, text, start):
        return {
            "speaker": speaker,
            "words": [
                {
                    "text": word, "start": start + index, "end": start + index + 0.8,
                    "confidence": 0.9, "alternatives": [["иначе", 0.3]],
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


DETAILS = Details("recording.mp3", 31.5, "ru", name="Anna, the second talk")


class InterviewStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name, "recording.interview.alumenans")
        self.secret = StudySecret(b"s" * 16, b"k" * 32)
        self.store = InterviewStore(self.path, self.secret)

    def tearDown(self):
        self.store.close()
        self.temporary.cleanup()

    def reopened(self):
        self.store.close()
        self.store = InterviewStore(self.path, self.secret)
        return self.store

    def test_a_new_file_holds_no_transcript(self):
        self.assertIsNone(self.store.load())
        self.assertIsNone(self.store.machine())

    def test_a_transcription_reads_back_as_it_was(self):
        machine = machine_transcript()
        self.store.create(machine, DETAILS)
        store = self.reopened()
        self.assertEqual(store.load(), Interview(transcript=machine))
        self.assertEqual(store.machine(), machine)

    def test_an_edit_is_saved_and_the_machine_transcript_is_not_touched(self):
        machine = machine_transcript()
        self.store.create(machine, DETAILS)
        start = Interview(transcript=machine)
        edited = retext(start, 2, "Хорошо. А как у тебя дела?")
        self.store.save(edited, start)
        store = self.reopened()
        self.assertEqual(store.load(), edited)
        self.assertEqual(store.machine(), machine)

    def test_only_the_changed_turns_are_rewritten(self):
        machine = machine_transcript()
        self.store.create(machine, DETAILS)
        connection = self.store.connect()
        start = Interview(transcript=machine)
        edited = retext(start, 2, "Хорошо.")
        before = connection.total_changes
        self.store.save(edited, start)
        # One turn deleted with its 4 words and written back with 1, the
        # order of 3 turns, the counters.
        self.assertEqual(connection.total_changes - before, 1 + 4 + 1 + 1 + 3 + 1)

    def test_going_back_to_an_earlier_version_is_a_save_too(self):
        machine = machine_transcript()
        self.store.create(machine, DETAILS)
        start = Interview(transcript=machine)
        edited = follow(start, *editing.split_turn(machine, 2, 2))
        self.store.save(edited, start)
        self.store.save(start, edited)
        self.assertEqual(self.reopened().load(), start)

    def test_any_run_of_edits_reads_back(self):
        texts = ["да", "нет, не так", "ну — вот", "Қазақстанда были", ""]
        for seed in range(10):
            dice = random.Random(seed)
            current = Interview(transcript=machine_transcript())
            self.store.create(current.transcript, DETAILS)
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
        self.store.create(machine, DETAILS)
        start = Interview(transcript=machine)
        edited = add_entity(retext(start, 1, "Здравствуйте."), [(4, 4)], "person", Masked("Персона 1"))
        edited = set_topic(dismiss(edited, [(5, 5)], Hint.PROOFREADING), 2, "Work")
        edited = name_speaker(edited, 1, "Anna")
        self.store.save(edited, start)
        self.store.create(machine, DETAILS)
        self.assertEqual(self.reopened().load(), start)

    def test_a_file_of_a_schema_nobody_can_convert_is_refused(self):
        for version in ("1", str(SCHEMA_VERSION + 1), "new"):
            with self.subTest(version=version):
                self.path.unlink(missing_ok=True)
                other = cipher.connect(self.path, self.secret)
                other.executescript(
                    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                    f"INSERT INTO meta VALUES ('schema', '{version}');"
                )
                other.close()
                with self.assertRaisesRegex(InterviewFileError, "another version"):
                    InterviewStore(self.path, self.secret).connect()
                with self.assertRaisesRegex(InterviewFileError, "another version"):
                    summarize(self.path, self.secret)

    # -- beside the transcript -------------------------------------------------

    def test_the_details_read_back_and_what_the_person_changes_of_them(self):
        self.assertIsNone(self.store.details())
        self.store.create(machine_transcript(), DETAILS)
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
                "recording.mp3", 31.5, "ru", "Anna", "anonymization", "Interview 3",
                7, details.exported_at, "Interview 3-anonymized.txt",
            ),
        )

    def test_the_annotations_read_back(self):
        machine = machine_transcript()
        self.store.create(machine, DETAILS)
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
        self.store.create(machine, DETAILS)
        start = Interview(transcript=machine)
        annotated = add_entity(start, [(1, 1), (4, 4)], "person", Masked("Персона 1"))
        self.store.save(annotated, start)
        connection = self.store.connect()
        before = connection.total_changes
        self.store.save(dismiss(annotated, [(2, 3)], Hint.PROOFREADING), annotated)
        # The order of 3 turns, the counters, one dismissal.
        self.assertEqual(connection.total_changes - before, 3 + 1 + 1)

    def test_the_summary_for_the_list_of_interviews(self):
        self.store.connect()
        self.assertIsNone(summarize(self.path, self.secret))  # no interview in it
        machine = machine_transcript()
        self.store.create(machine, DETAILS)
        start = Interview(transcript=machine)
        edited = retext(start, 2, "Хорошо. А у вас как?")
        self.store.save(edited, start)
        self.store.close()
        # A file that was never told where its recording is knows of none.
        self.assertEqual(summarize(self.path, self.secret).recording_files, ())
        self.store.remember_recording([Path("elsewhere", "recording.mp3")])
        # Starting anew from another transcription keeps it: it is of the same recording.
        self.store.create(machine, DETAILS)
        self.store.save(edited, start)
        self.store.set_export_name("Interview 3")
        self.store.remember_export(edited.revision, "Interview 3-anonymized.txt")
        self.store.close()
        summary = summarize(self.path, self.secret)
        self.assertEqual(
            summary,
            Summary(
                self.path,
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
        self.store.close()
        self.assertFalse(summarize(self.path, self.secret).exported)
        with self.assertRaises(cipher.CipherError):
            summarize(self.path, StudySecret(b"s" * 16, b"x" * 32))

    def test_a_recording_in_the_study_folder_moves_with_it_and_one_elsewhere_does_not(self):
        home = Path(self.temporary.name).resolve()
        self.store.create(machine_transcript(), DETAILS)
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
        self.store.create(machine_transcript(), DETAILS)
        self.store.close()
        with patch("alumenans.storage.interview_store._migrate", side_effect=dbapi2.OperationalError("readonly")):
            with self.assertRaises(InterviewFileError):
                InterviewStore(self.path, self.secret).connect()

    def test_another_password_is_refused(self):
        self.store.create(machine_transcript(), DETAILS)
        self.store.close()
        other = InterviewStore(self.path, StudySecret(b"s" * 16, b"x" * 32))
        with self.assertRaises(InterviewFileError):
            other.connect()


class FolderTests(unittest.TestCase):
    """Where interview files are, and which of them a study can read."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)
        self.secret = StudySecret(b"s" * 16, b"k" * 32)

    def save(self, recording, secret, language="ru"):
        store = InterviewStore(interview_path_for(self.home / recording, self.home), secret)
        store.create(machine_transcript(), Details(recording, 31.5, language))
        store.close()

    def test_the_file_is_named_after_the_recording_and_lives_in_the_study(self):
        self.assertEqual(
            interview_path_for("/audio/interview-3.mp3", "/study"),
            Path("/study/interview-3.interview.alumenans"),
        )

    def test_a_new_interview_gets_a_name_no_file_has(self):
        self.assertEqual(new_interview_path(self.home / "a.mp3", self.home).name, "a.interview.alumenans")
        self.save("a.mp3", self.secret)
        self.assertEqual(new_interview_path(self.home / "a.mp3", self.home).name, "a-2.interview.alumenans")

    def test_no_recording_name_turns_into_the_study_file(self):
        for recording in ("study.mp3", "Study.m4a", "STUDY.wav"):
            with self.subTest(recording=recording):
                path = interview_path_for(f"/audio/{recording}", "/study")
                self.assertNotEqual(path.name.casefold(), STUDY_FILE_NAME.casefold())

    def test_the_listing_finds_interviews_and_skips_the_study_file(self):
        (self.home / STUDY_FILE_NAME).write_bytes(b"study")
        self.save("interview-1.mp3", self.secret)
        found, unreadable = summaries(self.home, self.secret, "ru")
        self.assertEqual([item.details.recording for item in found], ["interview-1.mp3"])
        self.assertEqual(unreadable, [])
        # Reading the list leaves no "-wal" or "-shm" files behind.
        self.assertEqual(
            sorted(item.name for item in self.home.iterdir()),
            sorted(["interview-1.interview.alumenans", STUDY_FILE_NAME]),
        )

    def test_files_that_cannot_be_read_are_reported_and_not_dropped(self):
        self.save("mine.mp3", self.secret)
        self.save("theirs.mp3", StudySecret(b"t" * 16, b"k" * 32))
        self.save("english.mp3", self.secret, language="en")
        plain = interview_path_for(self.home / "old.mp3", self.home)
        sqlite3.connect(plain).execute("CREATE TABLE t (x)").connection.close()
        found, unreadable = summaries(self.home, self.secret, "ru")
        self.assertEqual([item.details.recording for item in found], ["mine.mp3"])
        self.assertEqual(
            sorted(name for name, _ in unreadable),
            sorted([plain.name, "theirs.interview.alumenans", "english.interview.alumenans"]),
        )
        self.assertTrue(all(error for _, error in unreadable))

    def test_a_damaged_file_is_reported_and_does_not_hide_the_others(self):
        self.save("mine.mp3", self.secret)
        self.save("damaged.mp3", self.secret)

        def damaged(path, secret):
            if path.name.startswith("damaged"):
                raise dbapi2.DatabaseError("database disk image is malformed")
            return summarize(path, secret)

        with patch("alumenans.storage.interview_store.summarize", damaged):
            found, unreadable = summaries(self.home, self.secret, "ru")
        self.assertEqual([item.details.recording for item in found], ["mine.mp3"])
        self.assertEqual(unreadable, [("damaged.interview.alumenans", "database disk image is malformed")])

    def test_a_file_that_was_deleted_meanwhile_is_left_out_and_not_made_again(self):
        self.save("gone.mp3", self.secret)

        def deleted_first(path, secret):
            path.unlink()
            return summarize(path, secret)

        with patch("alumenans.storage.interview_store.summarize", deleted_first):
            self.assertEqual(summaries(self.home, self.secret, "ru"), ([], []))
        self.assertEqual(list(self.home.iterdir()), [])


if __name__ == "__main__":
    unittest.main()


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

        old = cipher.connect(self.path, self.secret)
        old.executescript(INTERVIEW_10)
        old.executescript(
            """
            INSERT INTO meta VALUES ('schema', '10');
            INSERT INTO interview VALUES (1, 'Study_AB_3_Anna.m4a', 31.5, 'A guide.', 'Notes.', 'ru');
            INSERT INTO machine_transcript VALUES (1, x'00');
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
        old.commit()
        old.close()

    def test_a_file_of_schema_10_opens_with_its_interview(self):
        self.schema_10()
        store = InterviewStore(self.path, self.secret)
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
        self.assertEqual(
            store.details(), Details("Study_AB_3_Anna.m4a", 31.5, "ru", name="Study_AB_3_Anna")
        )
        connection = store.connect()
        tables = {tuple(row) for row in connection.execute("SELECT name, group_concat(column) FROM (SELECT m.name AS name, p.name AS column FROM sqlite_master m, pragma_table_info(m.name) p WHERE m.type = 'table' ORDER BY m.name, p.cid) GROUP BY name")}
        fresh = InterviewStore(Path(self.temporary.name, "fresh.interview.alumenans"), self.secret)
        self.addCleanup(fresh.close)
        self.assertEqual(
            tables,
            {tuple(row) for row in fresh.connect().execute("SELECT name, group_concat(column) FROM (SELECT m.name AS name, p.name AS column FROM sqlite_master m, pragma_table_info(m.name) p WHERE m.type = 'table' ORDER BY m.name, p.cid) GROUP BY name")},
        )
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

    def test_a_file_without_an_interview_converts(self):
        old = cipher.connect(self.path, self.secret)
        old.executescript(INTERVIEW_10)
        old.execute("INSERT INTO meta VALUES ('schema', '10')")
        old.commit()
        old.close()
        self.assertIsNone(summarize(self.path, self.secret))
