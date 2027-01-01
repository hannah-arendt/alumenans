"""An unlocked study: the handle that holds its open study file."""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path
from typing import Sequence

from alumenans import languages, media
from alumenans.document.interview import Interview
from alumenans.document.transcript import from_machine_turns
from alumenans.errors import UserError
from alumenans.i18n import t
from alumenans.languages import Language
from alumenans.lexicon import Vocabulary
from alumenans.storage import cipher, database
from alumenans.storage.cipher import StudySecret
from alumenans.storage.interview_store import INTERVIEW_SUFFIX, Details, InterviewStore, summarize
from alumenans.storage.study_store import STUDY_FILE_NAME, StudyStore
from alumenans.study.open_interview import OpenInterview, Tab
from alumenans.study.recording import Recording
from alumenans.study.study import (
    Export,
    Forgotten,
    Study,
    StudyError,
    Unstarted,
    Worked,
    located,
    name_order,
    new_interview_path,
)

# The longest word that the vocabulary takes, in characters.
WORD_LENGTH = 80


class OpenStudy:
    """An unlocked study.

    It holds the study's folder, the secret that decrypts its files, the
    open study file, and the language of its recordings. Every change to
    the study's files goes through it. It keeps no copy of the study's
    contents: `look` reads them from disk. A lock serializes its methods."""

    def __init__(self, folder: Path, secret: StudySecret, store: StudyStore, language: Language) -> None:
        self.folder = folder
        self.language = language
        self._secret = secret
        self._store = store
        # pywebview runs every call from the frontend on a new thread, so
        # this lock serializes the methods. The study file is a single
        # connection, and a method that reads the folder must not run
        # concurrently with a method that converts or deletes one of its
        # files.
        self._lock = threading.Lock()

    @staticmethod
    def exists(folder: Path) -> bool:
        """Returns whether `folder` holds a study."""

        return (folder / STUDY_FILE_NAME).is_file()

    @classmethod
    def unlock(cls, folder: Path, password: str) -> OpenStudy:
        """Opens the study in `folder` with its password. Raises
        StudyError if the folder holds no study, and cipher.WrongPassword
        if the password is wrong."""

        if not cls.exists(folder):
            raise StudyError(t("study.no_study_file"))
        return cls.open(folder, StudySecret.for_file(folder / STUDY_FILE_NAME, password))

    @classmethod
    def create(cls, folder: Path, password: str, language: str) -> OpenStudy:
        """Starts a new study in `folder`, protected by a new password.
        `language` is the code of the language that its interviews are
        recorded in. Raises StudyError if the folder already holds a
        study or the password is too short."""

        if cls.exists(folder):
            raise StudyError(t("study.already_exists"))
        if len(password) < cipher.MIN_PASSWORD_LENGTH:
            raise StudyError(t("study.password_too_short", n=cipher.MIN_PASSWORD_LENGTH))
        # Before the key is derived, which takes a moment.
        languages.get(language)
        return cls.new(folder, StudySecret.create(password), language)

    @classmethod
    def open(cls, folder: Path, secret: StudySecret) -> OpenStudy:
        """Opens the study in `folder` with the secret of its password.
        Raises cipher.WrongPassword if the secret does not open the study
        file, and StudyError if the study is in a language that this app
        does not know."""

        store = StudyStore.open(folder / STUDY_FILE_NAME, secret)
        try:
            code = store.language()
            try:
                language = languages.get(code)
            except languages.UnknownLanguage:
                raise StudyError(t("study.unknown_language", code=code)) from None
        except BaseException:
            store.close()
            raise
        return cls(folder, secret, store, language)

    @classmethod
    def new(cls, folder: Path, secret: StudySecret, language: str) -> OpenStudy:
        """Starts a new study in `folder`, whose files are encrypted with
        `secret`. `language` is the code of the language that its
        interviews are recorded in."""

        found = languages.get(language)
        return cls(folder, secret, StudyStore.create(folder / STUDY_FILE_NAME, secret, language), found)

    def close(self) -> None:
        """Closes the study file."""

        with self._lock:
            try:
                self._store.close()
            except Exception:
                pass

    # -- reading the study ---------------------------------------------------------

    def look(self) -> Study:
        """Reads the study as it is on disk now: the study file, the
        interview files of the folder, and the media files of the folder.

        The list is based on the interview files, not on the recordings:
        a recording may be deleted once it has been transcribed, and the
        work on it must stay in the list.

        An interview file that cannot be read is reported in `unreadable`
        and not left out: it may be someone's whole interview. An interview
        in another language than the study is such a file."""

        with self._lock:
            items = sorted(self.folder.iterdir())
            entries: list[Worked | Unstarted] = []
            unreadable: list[str] = []
            claimed: set[Path] = set()
            for item in items:
                if not item.name.endswith(INTERVIEW_SUFFIX):
                    continue
                try:
                    summary = summarize(item, self._secret)
                    if summary.details.language != self.language.code:
                        raise StudyError(t("interview.other_language"))
                except (UserError, OSError) as error:
                    # A file that was deleted while the folder was being
                    # read is left out.
                    if item.exists():
                        unreadable.append(t("api.unreadable_interview", name=item.name, error=error))
                    continue
                details = summary.details
                recording = located(summary.recording_files)
                claimed.update(recording)
                entries.append(
                    Worked(
                        item,
                        details.name,
                        summary.recording_files,
                        recording,
                        details.duration,
                        details.stage,
                        Export(details.export_name, details.exported_at, details.exported_file, summary.exported),
                    )
                )
            for item in items:
                if item.suffix.lower() in media.SUFFIXES and item.resolve() not in claimed:
                    entries.append(Unstarted(item.resolve()))
            entries.sort(key=lambda entry: name_order(entry.name))
            return Study(
                self.folder,
                self._store.title() or self.folder.name,
                self.language,
                (*entries, *(Forgotten(*record) for record in self._store.forgotten())),
                tuple(unreadable),
            )

    def rename(self, title: str) -> None:
        """Changes the title of the study."""

        with self._lock:
            self._store.set_title(title)

    # -- the interviews -------------------------------------------------------------

    def _opened(self, entry: Worked) -> InterviewStore:
        """Opens the file of an interview. Raises StudyError if the file
        is no longer there."""

        try:
            return InterviewStore.open(entry.file, self._secret)
        except FileNotFoundError:
            raise StudyError(t("api.work_file_not_found")) from None

    def open_interview(self, entry: Worked, recording: Recording | None) -> OpenInterview:
        """Opens an interview of the study for work. If `recording` is
        given, the interview file stores these files as the place of its
        recording. Raises StudyError if the file is no longer there."""

        with self._lock:
            store = self._opened(entry)
            try:
                interview = store.load()
                if recording is not None:
                    store.remember_recording(recording.paths)
            except BaseException:
                store.close()
                raise
            return OpenInterview(store, interview, self.language)

    def create_interview(
        self, recording: Recording, result: dict, name: str, instead_of: Worked | None
    ) -> OpenInterview:
        """Creates the interview of a finished transcription of
        `recording`, and opens it. `result` is the result of the
        transcription: the duration of the recording, the turns, and the
        table of the speech model that the words were read from.

        If `instead_of` is given, the new interview replaces that
        interview, in the same file. It keeps that interview's name,
        unless `name` is given, and its name for export. If an anonymized
        text of the old interview was saved, the file still records that,
        but as a text that is out of date. If the file of that interview
        is no longer there, the new interview gets a new file and keeps
        only the name.

        Otherwise the interview gets a new file in the study's folder. If
        `name` is empty, the interview is named after the recording."""

        with self._lock:
            # The module of the table imports numpy, which the app does
            # not load until it needs it.
            from alumenans.document import speech_table

            machine = from_machine_turns(result.get("turns") or [])
            duration = float(result.get("duration") or 0.0)
            table = speech_table.from_json(result["table"]) if result.get("table") else None
            # The file of the old interview was there when the transcription
            # began, and may be gone by now. The result is still kept.
            replaces = instead_of is not None and instead_of.file.is_file()
            if replaces:
                store = self._opened(instead_of)
            else:
                kept = instead_of.name if instead_of is not None else recording.first.stem
                details = Details(duration, self.language.code, name or kept)
                path = new_interview_path(recording.first, self.folder)
                store = InterviewStore.create(path, self._secret, machine, details, table)
            try:
                if replaces:
                    was = store.details()
                    # -1 is not a revision of the new interview, so a text
                    # that was saved earlier counts as out of date.
                    stale = None if was.exported_at is None else -1
                    store.restart(
                        machine,
                        replace(
                            was,
                            duration=duration,
                            name=name or was.name,
                            stage=Tab.PROOFREADING,
                            exported_revision=stale,
                        ),
                        table,
                    )
                store.remember_recording(recording.paths)
            except BaseException:
                store.close()
                raise
            return OpenInterview(store, Interview(transcript=machine), self.language)

    def rename_interview(self, entry: Worked, name: str) -> None:
        """Changes the name of an interview. The names of its files do not
        change. Raises StudyError if the interview's file is no longer
        there."""

        with self._lock:
            store = self._opened(entry)
            try:
                store.set_name(name)
            finally:
                store.close()

    def attach_recording(self, entry: Worked, paths: Sequence[Path]) -> None:
        """Stores these files in an interview file as the place of its
        recording. Raises StudyError if the interview's file is no longer
        there."""

        with self._lock:
            store = self._opened(entry)
            try:
                store.remember_recording(paths)
            finally:
                store.close()

    def delete_interview(self, entry: Worked, with_recording: bool) -> None:
        """Deletes the file of an interview, and the files of its recording
        if `with_recording` is true. The files are deleted for good, not
        moved to a bin.

        If the anonymized text of the interview was saved, the study file
        keeps a record of that, under the name of the saved file. (The
        name for export may have changed since the text was saved.)"""

        with self._lock:
            for path in entry.recording if with_recording else ():
                path.unlink(missing_ok=True)
            database.delete(entry.file)
            if entry.export.at:
                self._store.add_forgotten(entry.export.file or entry.export.name, entry.export.at)

    # -- the vocabulary: words that proofreading does not flag ---------------------

    def vocabulary(self) -> Vocabulary:
        """Returns the vocabulary of the study: the words that the user
        asked the study to remember. Their category is not known."""

        with self._lock:
            return Vocabulary.of(self._store.words())

    def add_word(self, word: str) -> str:
        """Adds a word to the vocabulary, with single spaces between its
        parts. Returns the word as it was stored. Raises StudyError if the
        word is empty or too long."""

        word = " ".join(word.split())
        if not word or len(word) > WORD_LENGTH:
            raise StudyError(t("study.bad_word"))
        with self._lock:
            self._store.add_word(word)
        return word

    def remove_word(self, word: str) -> None:
        """Removes a word from the vocabulary."""

        with self._lock:
            self._store.remove_word(word)
