"""The recording of one interview: its audio files."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from alumenans import media


@dataclass(frozen=True)
class Recording:
    """The audio files of one interview.

    Usually there is one file. An interview that was interrupted is recorded
    as several files. The player loads each file separately, but the
    transcript treats them as one continuous recording."""

    paths: tuple[Path, ...]
    # The duration of each file, in seconds. It is 0 for a file whose
    # duration cannot be read.
    durations: tuple[float, ...]
    # Included in the audio URL, so that the player does not reuse cached
    # audio from a recording that was chosen earlier.
    token: str

    @classmethod
    def of(cls, paths) -> Recording:
        """Makes the recording that consists of these files, and reads
        the duration of each."""

        # Paths are resolved so that the same file always compares equal,
        # whichever way it was reached.
        paths = tuple(Path(path).resolve() for path in paths)
        return cls(paths, tuple(media.duration(path) or 0.0 for path in paths), f"{time.time_ns():x}")

    @property
    def first(self) -> Path:
        """The first file of the recording."""

        return self.paths[0]
