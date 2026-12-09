"""The study file: the vocabularies of a study."""

import os
import tempfile
import unittest
from pathlib import Path

from alumenans import languages
from alumenans import i18n
from alumenans.storage import cipher
from alumenans.lexicon import Lexicon
from alumenans.storage.cipher import StudySecret
from alumenans.storage.study_store import STUDY_FILE_NAME, StudyError, StudyStore


RU = languages.get("ru")


def setUpModule():
    i18n.set_language("en", persist=False)


class StudyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / STUDY_FILE_NAME
        self.secret = StudySecret(os.urandom(16), os.urandom(32))

    def test_a_study_keeps_the_language_it_was_created_in(self):
        with StudyStore(self.path, self.secret) as store:
            with self.assertRaises(ValueError):
                store.ensure_study()
            study = store.ensure_study("ru")
        with StudyStore(self.path, self.secret) as store:
            self.assertEqual(store.ensure_study("en"), study)
            self.assertEqual(store.load_study()["language"], "ru")

    def test_a_file_of_another_version_is_refused(self):
        old = cipher.connect(self.path, self.secret)
        old.executescript(
            "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
            "INSERT INTO meta VALUES ('schema', '2');"
        )
        old.close()
        with self.assertRaisesRegex(StudyError, "another version"):
            StudyStore(self.path, self.secret).connect()


class VocabularyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.store = StudyStore(self.folder / STUDY_FILE_NAME, StudySecret(os.urandom(16), os.urandom(32)))
        self.addCleanup(self.store.close)
        self.study = self.store.ensure_study("ru")

    def file(self, name, text):
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_a_new_study_has_only_its_own_empty_vocabulary(self):
        self.assertEqual(self.store.vocabularies(self.study), [""])

    def test_the_words_the_person_remembers_are_the_study_s_own_vocabulary(self):
        self.store.add_word(self.study, "задонатить")
        self.store.add_word(self.study, "отписка")
        self.assertEqual(self.store.vocabularies(self.study), ["задонатить\nотписка"])

    def test_a_file_is_copied_into_the_study(self):
        path = self.file("names.txt", "Пакман\nМедиазона, МЗ\n")
        self.store.add_vocabulary(self.study, path)
        path.unlink()

        self.assertEqual(self.store.vocabularies(self.study), ["", "Пакман\nМедиазона, МЗ\n"])
        lexicon = Lexicon(RU, self.store.vocabularies(self.study))
        self.assertTrue(lexicon.knows("Пакмана"))
        # The copy is inside the encrypted file, not readable from outside.
        self.assertNotIn("Пакман".encode("utf-8"), (self.folder / STUDY_FILE_NAME).read_bytes())

    def test_the_same_file_again_replaces_its_copy_and_another_file_is_one_more(self):
        self.store.add_vocabulary(self.study, self.file("names.txt", "Пакман\n"))
        self.store.add_vocabulary(self.study, self.file("names.txt", "Росстат\n"))
        self.store.add_vocabulary(self.study, self.file("slang.txt", "задонатить\n"))
        self.assertEqual(
            sorted(self.store.vocabularies(self.study)), ["", "Росстат\n", "задонатить\n"]
        )

    def test_other_documents_of_the_study_are_not_vocabularies(self):
        self.store.save_document(self.study, filename="field.txt", text="Заметки о поле.")
        self.assertEqual(self.store.vocabularies(self.study), [""])

    def test_a_file_that_is_not_text_is_refused(self):
        path = self.folder / "names.bin"
        path.write_bytes(b"\xff\xfe\x00\x01")
        with self.assertRaises(StudyError):
            self.store.add_vocabulary(self.study, path)
        with self.assertRaises(StudyError):
            self.store.add_vocabulary(self.study, self.folder / "missing.txt")


if __name__ == "__main__":
    unittest.main()
