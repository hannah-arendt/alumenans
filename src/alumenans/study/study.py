"""A study as it is on disk at one moment: its title, its language and the
list of its interviews.

The types here are immutable. `OpenStudy.look` makes a `Study` by reading
the study file and the folder, and looking again makes a new one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from alumenans.errors import UserError
from alumenans.i18n import t
from alumenans.languages import Language
from alumenans.storage.interview_store import INTERVIEW_SUFFIX


class StudyError(UserError):
    """Something cannot be done with a study or with one of its
    interviews. The message is written for the user."""


@dataclass(frozen=True)
class Export:
    """The export of an interview: the name that its exported files carry,
    and the anonymized text that was last saved."""

    # The name that the saved files carry. It is empty until the export
    # tab is first opened.
    name: str = ""
    # When the anonymized text was last saved, and the name of the file.
    # Both are None if it was never saved.
    at: float | None = None
    file: str | None = None
    # Whether the text that was saved is of the interview as it stands now.
    current: bool = False


@dataclass(frozen=True)
class Worked:
    """An interview that has an interview file: it was transcribed."""

    # The interview file.
    file: Path
    name: str
    # Where the files of the recording should be, as the interview file
    # remembers them.
    remembered: tuple[str, ...]
    # The files of the recording. It is empty unless every remembered file
    # is where it should be.
    recording: tuple[Path, ...]
    # The duration of the recording when it was transcribed, in seconds.
    duration: float
    # The tab that the interview was left on.
    stage: str
    export: Export

    @property
    def key(self) -> str:
        """The key of the entry. Every entry of a study has a key, and no
        two entries have the same."""

        return str(self.file)


@dataclass(frozen=True)
class Unstarted:
    """A media file in the study's folder that is not the recording of any
    interview: an interview that is not transcribed yet."""

    file: Path

    @property
    def key(self) -> str:
        return str(self.file)

    @property
    def name(self) -> str:
        return self.file.stem


@dataclass(frozen=True)
class Forgotten:
    """A record of an interview that was deleted after its anonymized
    text had been saved. `name` is the name of the saved file."""

    id: int
    name: str
    exported_at: float
    forgotten_at: float

    @property
    def key(self) -> str:
        return f"forgotten:{self.id}"


Entry = Worked | Unstarted | Forgotten


@dataclass(frozen=True)
class Study:
    """A study as it was at one look at its folder."""

    folder: Path
    title: str
    language: Language
    # The interviews that have a file and the recordings that have none,
    # in the order of their names. After them, the records of deleted
    # interviews.
    entries: tuple[Entry, ...] = ()
    # One message for each interview file that could not be read. Such a
    # file may be a whole interview, so it must not vanish silently.
    unreadable: tuple[str, ...] = ()

    def entry(self, key: str) -> Entry:
        """Returns the entry with this key. Raises StudyError if there is none."""

        for entry in self.entries:
            if entry.key == key:
                return entry
        raise StudyError(t("api.work_file_not_found"))

    def worked(self, key: str) -> Worked:
        """Returns the interview with this key. Raises StudyError if the
        key names no entry, or an entry that has no interview file."""

        entry = self.entry(key)
        if not isinstance(entry, Worked):
            raise StudyError(t("api.work_file_not_found"))
        return entry

    def owner(self, paths, but: Worked | None = None) -> Worked | None:
        """Returns the interview, other than `but`, that has one of these
        files in its recording, or None. A file is the recording of at
        most one interview."""

        files = {Path(path) for path in paths}
        for entry in self.entries:
            if isinstance(entry, Worked) and entry != but and not files.isdisjoint(entry.recording):
                return entry
        return None

    def started_from(self, file: Path) -> Worked | None:
        """Returns the interview whose recording begins with this file, or None."""

        for entry in self.entries:
            if isinstance(entry, Worked) and entry.recording and entry.recording[0] == file:
                return entry
        return None


_UNSAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_file_name(name: str) -> str:
    """Returns `name` as it can stand in a file name: without the
    characters that a file system refuses."""

    return _UNSAFE_NAME.sub("_", name).strip(" .")


def interview_path_for(media_path: str | Path, folder: str | Path) -> Path:
    """Returns the path of the interview file that is named after a
    recording. The file is in the study's folder `folder` and not beside
    the recording, which may be deleted once the interview has been
    processed."""

    stem = safe_file_name(Path(media_path).stem) or "interview"
    return Path(folder) / f"{stem}{INTERVIEW_SUFFIX}"


def new_interview_path(media_path: str | Path, folder: str | Path) -> Path:
    """Returns a path for the file of a new interview of a recording: the
    file is named after the recording, with a number if that name is
    taken."""

    path = interview_path_for(media_path, folder)
    stem = path.name[: -len(INTERVIEW_SUFFIX)]
    number = 1
    while path.exists():
        number += 1
        path = path.with_name(f"{stem}-{number}{INTERVIEW_SUFFIX}")
    return path


def located(files) -> tuple[Path, ...]:
    """Returns the resolved paths of these files if every one of them
    exists, and an empty tuple otherwise."""

    files = [Path(file) for file in files]
    return tuple(file.resolve() for file in files) if all(file.is_file() for file in files) else ()


def name_order(name: str) -> list:
    """Returns the key that names are sorted by: a number inside a name
    counts by its value, so that "Interview 2" comes before "Interview 10"."""

    # `isdecimal`, as `\d` is: a superscript two is a digit and no number.
    return [int(piece) if piece.isdecimal() else piece.casefold() for piece in re.split(r"(\d+)", name)]
