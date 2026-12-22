"""An unlocked study: the handle that holds its open study file."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Sequence

from alumenans import languages, media
from alumenans.document.interview import Interview
from alumenans.document.transcript import from_machine_turns
from alumenans.i18n import t
from alumenans.languages import Language
from alumenans.storage import cipher
from alumenans.storage.cipher import StudySecret
from alumenans.storage.interview_store import (
    Details,
    InterviewFileError,
    InterviewStore,
    new_interview_path,
    summaries,
)
from alumenans.storage.study_store import StudyError, StudyStore, study_path_for
from alumenans.study.open_interview import OpenInterview
from alumenans.study.recording import Recording
from alumenans.study.study import Export, Forgotten, Study, Unstarted, Worked, located, name_order


class OpenStudy:
    """An unlocked study.

    It holds the study's folder, the secret that decrypts its files, the
    open study file, and the language of its recordings. Every change to
    the study's files goes through it. It keeps no copy of what is on
    disk: `look` reads it."""

    def __init__(self, folder: Path, secret: StudySecret, store: StudyStore, language: Language) -> None:
        self.folder = folder
        self.language = language
        self._secret = secret
        self._store = store
        # pywebview runs every call from the frontend on a new thread, but the
        # study file is a single connection, so a lock guards it.
        self._lock = threading.Lock()

    @classmethod
    def unlock(cls, folder: Path, password: str) -> OpenStudy:
        """Opens the study in `folder` with its password. Raises
        StudyError if the folder holds no study, and cipher.WrongPassword
        if the password is wrong."""

        target = study_path_for(folder)
        if not target.is_file():
            raise StudyError(t("study.no_study_file"))
        secret = StudySecret.for_file(target, password)
        # A trial open: a wrong password must not leave the study half-unlocked.
        cipher.connect(target, secret).close()
        return cls.open(folder, secret)

    @classmethod
    def create(cls, folder: Path, password: str, language: str) -> OpenStudy:
        """Starts a new study in `folder`, protected by a new password.
        `language` is the code of the language that its interviews are
        recorded in. Raises StudyError if the folder already holds a
        study or the password is too short."""

        if study_path_for(folder).is_file():
            raise StudyError(t("study.already_exists"))
        if len(password) < cipher.MIN_PASSWORD_LENGTH:
            raise StudyError(t("study.password_too_short", n=cipher.MIN_PASSWORD_LENGTH))
        languages.get(language)
        return cls.open(folder, StudySecret.create(password), language)

    @classmethod
    def open(cls, folder: Path, secret: StudySecret, language: str | None = None) -> OpenStudy:
        """Opens the study in `folder` with the secret of its password.
        If `language` (a language code) is given, the study file is
        created first, for recordings in that language. A study without a
        title is given the name of its folder."""

        store = StudyStore(study_path_for(folder), secret)
        try:
            store.ensure_study(language)
            saved = store.load_study()
            try:
                found = languages.get(saved["language"])
            except languages.UnknownLanguage:
                raise StudyError(t("study.unknown_language", code=saved["language"])) from None
            if not saved["title"]:
                store.set_title(folder.name)
            return cls(folder, secret, store, found)
        except BaseException:
            store.close()
            raise

    def close(self) -> None:
        with self._lock:
            try:
                self._store.close()
            except Exception:
                pass

    # -- what is on disk ----------------------------------------------------------

    def look(self) -> Study:
        """Reads the study as it is on disk now: the study file, the
        interview files of the folder, and the media files of the folder.

        The list is based on the interview files, not on the recordings:
        a recording may be deleted once it has been transcribed, and the
        work on it must stay in the list."""

        with self._lock:
            title = self._store.load_study()["title"]
            forgotten = self._store.forgotten()
        found, unreadable = summaries(self.folder, self._secret, self.language.code)
        entries: list[Worked | Unstarted] = []
        claimed: set[Path] = set()
        for summary in found:
            details = summary.details
            recording = located(summary.recording_files)
            claimed.update(recording)
            entries.append(
                Worked(
                    summary.path,
                    details.name,
                    summary.recording_files,
                    recording,
                    details.duration,
                    details.stage,
                    Export(details.export_name, details.exported_at, details.exported_file, summary.exported),
                )
            )
        for item in sorted(self.folder.iterdir()):
            if item.suffix.lower() in media.SUFFIXES and item.resolve() not in claimed:
                entries.append(Unstarted(item.resolve()))
        entries.sort(key=lambda entry: name_order(entry.name))
        return Study(
            self.folder,
            title or self.folder.name,
            self.language,
            (*entries, *(Forgotten(**line) for line in forgotten)),
            tuple(t("api.unreadable_interview", name=name, error=error) for name, error in unreadable),
        )

    def rename(self, title: str) -> None:
        with self._lock:
            self._store.set_title(title)

    # -- the interviews -------------------------------------------------------------

    def open_interview(self, entry: Worked, recording: Recording | None) -> OpenInterview | None:
        """Opens an interview of the study to be worked on. Returns None
        if its file holds no interview. If `recording` is given, the
        interview file is told that this is where its recording is."""

        store = InterviewStore(entry.file, self._secret)
        try:
            interview = store.load()
            details = store.details()
            if details is not None and details.language != self.language.code:
                raise InterviewFileError(t("project.other_language"))
            if interview is None:
                store.close()
                return None
            if recording is not None:
                store.remember_recording(recording.paths)
        except BaseException:
            store.close()
            raise
        return OpenInterview(store, interview, self.language)

    def create_interview(
        self, recording: Recording, result: dict, name: str, instead_of: Worked | None
    ) -> OpenInterview:
        """Makes the interview of a finished transcription of `recording`,
        and opens it. `result` is the transcription's result.

        If `instead_of` is given, the new interview replaces the work on
        that one, in the same file. It keeps that interview's name, unless
        `name` is given, and its name for export. It also keeps the fact
        that an anonymized text was saved, as a text of an interview that
        is not this one any more. Otherwise the interview gets a file of
        its own in the study's folder, and without a name it is called
        after the recording."""

        path = instead_of.file if instead_of else new_interview_path(recording.first, self.folder)
        store = InterviewStore(path, self._secret)
        try:
            was = (store.details() if instead_of else None) or Details()
            machine = from_machine_turns(result.get("turns") or [])
            store.create(
                machine,
                Details(
                    recording=str(result.get("source_name") or ""),
                    duration=float(result.get("duration") or 0.0),
                    language=self.language.code,
                    name=name or (instead_of.name if instead_of else recording.first.stem),
                    export_name=was.export_name,
                    # No revision of the new interview is the one that was saved.
                    exported_revision=None if was.exported_at is None else -1,
                    exported_at=was.exported_at,
                    exported_file=was.exported_file,
                ),
            )
            store.remember_recording(recording.paths)
        except BaseException:
            store.close()
            raise
        return OpenInterview(store, Interview(transcript=machine), self.language)

    def rename_interview(self, entry: Worked, name: str) -> None:
        """Gives an interview another name. Its files keep theirs."""

        store = InterviewStore(entry.file, self._secret)
        try:
            store.set_name(name)
        finally:
            store.close()

    def attach_recording(self, entry: Worked, paths: Sequence[Path]) -> None:
        """Tells an interview that these files are its recording."""

        store = InterviewStore(entry.file, self._secret)
        try:
            store.remember_recording(paths)
        finally:
            store.close()

    def delete_interview(self, entry: Worked, with_recording: bool) -> None:
        """Deletes the file of an interview, and the files of its recording
        if `with_recording`. They are really deleted, not moved to a bin.
        If the anonymized text of the interview was saved, the study keeps
        a line about it, under the name of the file that it was saved as:
        the name for export may have been changed since."""

        for path in entry.recording if with_recording else ():
            path.unlink(missing_ok=True)
        # With the files that the database keeps beside its own.
        for suffix in ("", "-wal", "-shm"):
            entry.file.with_name(entry.file.name + suffix).unlink(missing_ok=True)
        if entry.export.at:
            with self._lock:
                self._store.add_forgotten(entry.export.file or entry.export.name, entry.export.at)

    # -- the vocabulary: words that proofreading does not flag ---------------------

    def vocabulary(self) -> list[str]:
        """Returns the words that the user asked the study to remember."""

        with self._lock:
            return self._store.words()

    def add_word(self, word: str) -> str:
        """Adds a word to the vocabulary. Returns the word as it was stored."""

        with self._lock:
            return self._store.add_word(word)

    def remove_word(self, word: str) -> None:
        with self._lock:
            self._store.remove_word(word)
