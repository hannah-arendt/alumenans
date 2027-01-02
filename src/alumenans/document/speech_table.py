"""The table of the speech model for a recording.

A speech model does not return text. For every frame of the recording (a
frame is 40 ms for the Russian model) it gives a log-probability to every
piece of its list: a letter, a few letters, a punctuation mark, or the blank
that stands for "nothing new here". The words of the transcript are read
from this table, and so are the other wordings that proofreading suggests.
The interview keeps the table beside the transcript, so that it can be read
again in another way without transcribing again.

This module holds the type and its conversion to bytes and back. Reading
words from a table is the job of `alumenans.transcription.decoding`.

**What is kept.** Of every frame, the pieces that have a log-probability
above `FLOOR`. A piece under the floor has no probability for a reader. A
frame that keeps nothing but blank keeps nothing at all, and is read as
blank with a probability of one.

**The stored form** is three columns, one after another, compressed with
zlib. Every number is an unsigned integer of 16 bits, with the low byte
first:

1. for every frame, how many pieces it keeps;
2. the kept pieces of all frames, frame after frame, each by its place in
   the model's list;
3. their log-probabilities, in the same order.

A log-probability is stored as a step: the range from the floor to zero is
divided into 65,535 equal steps. Equal steps are right for log-probabilities,
because an error in one is the same relative error in the probability
wherever in the range it is. Row k is frame k of the recording, so a frame
has its time by its place.
"""

from __future__ import annotations

import base64
import zlib
from dataclasses import dataclass
from functools import cached_property
from typing import Iterable, Mapping

import numpy as np

# A piece is kept if its log-probability is above this.
FLOOR = -9.0
# The number of steps into which the range from the floor to zero is divided.
_STEPS = 65535
_NUMBER = np.dtype("<u2")


@dataclass(frozen=True, eq=False)
class SpeechTable:
    # The name of the speech model that gave the table.
    model: str
    # The text of every piece of the model's list. A piece that begins a
    # word begins with a space.
    pieces: tuple[str, ...]
    # The place of the blank in that list.
    blank: int
    # The length of a frame, in seconds.
    frame_seconds: float
    # A kept piece has a log-probability above this.
    floor: float
    # The three columns of the stored form.
    counts: np.ndarray
    kept: np.ndarray
    steps: np.ndarray

    @classmethod
    def of(
        cls,
        runs: Iterable[np.ndarray],
        *,
        model: str,
        pieces: tuple[str, ...],
        blank: int,
        frame_seconds: float,
    ) -> SpeechTable:
        """Makes the table of a recording from the output of the speech
        model. `runs` are runs of frames, in the order of the recording.
        Each is an array with a row for every frame and a column for every
        piece, which holds the log-probabilities. The runs are taken one
        at a time, so the whole output never has to be in memory."""

        counts, kept, steps = [], [], []
        for rows in runs:
            above = rows > FLOOR
            # A frame that keeps nothing but blank keeps nothing.
            only_blank = above[:, blank] & (above.sum(axis=1) == 1)
            above[only_blank, blank] = False
            counts.append(above.sum(axis=1).astype(_NUMBER))
            kept.append(np.nonzero(above)[1].astype(_NUMBER))
            values = np.minimum(rows[above].astype(np.float64), 0.0)
            # A kept log-probability is never stored as the floor itself.
            steps.append(np.clip(np.rint((values - FLOOR) * (_STEPS / -FLOOR)), 1, _STEPS).astype(_NUMBER))

        def joined(parts: list[np.ndarray]) -> np.ndarray:
            return np.concatenate(parts) if parts else np.zeros(0, dtype=_NUMBER)

        return cls(model, pieces, blank, frame_seconds, FLOOR, joined(counts), joined(kept), joined(steps))

    @classmethod
    def from_content(
        cls,
        model: str,
        pieces: tuple[str, ...],
        blank: int,
        frame_seconds: float,
        floor: float,
        frames: int,
        content: bytes,
    ) -> SpeechTable:
        """Makes the table from its stored form: `content` is what
        `content()` returned for a table of `frames` frames.

        Raises ValueError if the content is not the stored form of such a
        table."""

        try:
            columns = zlib.decompress(content)
        except zlib.error as error:
            raise ValueError("the content of a speech table cannot be decompressed") from error
        if frames < 0 or len(columns) < 2 * frames:
            raise ValueError("the content of a speech table is too short")
        counts = np.frombuffer(columns, dtype=_NUMBER, count=frames)
        total = int(counts.sum(dtype=np.int64))
        if len(columns) != 2 * frames + 4 * total:
            raise ValueError("the content of a speech table does not have the length that its counts give")
        kept = np.frombuffer(columns, dtype=_NUMBER, count=total, offset=2 * frames)
        steps = np.frombuffer(columns, dtype=_NUMBER, count=total, offset=2 * frames + 2 * total)
        if not 0 <= blank < len(pieces) or (total and int(kept.max()) >= len(pieces)):
            raise ValueError("a speech table names a piece that its model does not have")
        return cls(model, tuple(pieces), blank, frame_seconds, floor, counts, kept, steps)

    def content(self) -> bytes:
        """Returns the stored form of the table: its three columns,
        compressed."""

        return zlib.compress(self.counts.tobytes() + self.kept.tobytes() + self.steps.tobytes())

    def as_json(self) -> dict:
        """Returns the table as the transcriber sends it to the app: what
        `from_json` takes."""

        return {
            "model": self.model,
            "pieces": list(self.pieces),
            "blank": self.blank,
            "frame_seconds": self.frame_seconds,
            "floor": self.floor,
            "frames": len(self),
            "content": base64.b64encode(self.content()).decode("ascii"),
        }

    def __len__(self) -> int:
        """Returns the number of frames."""

        return len(self.counts)

    @cached_property
    def _offsets(self) -> np.ndarray:
        """For every frame, the place of its first kept piece in the
        columns, and after the last frame the number of kept pieces."""

        return np.concatenate([[0], np.cumsum(self.counts, dtype=np.int64)])

    def frames(self, low: int, high: int) -> list[dict[int, float]]:
        """Returns the frames from `low` up to `high`, not including
        `high`. A frame is a dictionary that gives the log-probability of
        every piece that the frame keeps."""

        first, last = int(self._offsets[low]), int(self._offsets[high])
        kept = self.kept[first:last].tolist()
        values = (self.floor + self.steps[first:last].astype(np.float64) * (-self.floor / _STEPS)).tolist()
        frames = []
        place = 0
        for count in self.counts[low:high].tolist():
            frames.append(dict(zip(kept[place : place + count], values[place : place + count])) if count else {self.blank: 0.0})
            place += count
        return frames

    def stretches(self) -> list[tuple[int, int]]:
        """Returns the stretches of the table: the runs of frames between
        two frames that keep nothing but blank. Each is given by its first
        frame and the frame after its last. Nothing links the pieces on
        the two sides of a frame that is surely blank, so a stretch can be
        read by itself."""

        kept = np.concatenate([[False], self.counts > 0, [False]])
        edges = np.flatnonzero(kept[1:] != kept[:-1]).tolist()
        return list(zip(edges[::2], edges[1::2]))


def from_json(data: Mapping) -> SpeechTable:
    """Makes the table from what `SpeechTable.as_json` returned.

    Raises ValueError if `data` is not that."""

    try:
        return SpeechTable.from_content(
            str(data["model"]),
            tuple(str(piece) for piece in data["pieces"]),
            int(data["blank"]),
            float(data["frame_seconds"]),
            float(data["floor"]),
            int(data["frames"]),
            base64.b64decode(data["content"], validate=True),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"this is not a speech table: {error}") from error
