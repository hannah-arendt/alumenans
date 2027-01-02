"""Speech recognition: from the samples of a recording to the table of the
speech model for it.

The speech model cannot read a whole recording at once. So the recording is
cut into chunks of 20 seconds that begin 16 seconds apart, the model reads
each chunk on its own, and the tables of the chunks are joined into one
table (`joining`). The words are read from that table (`decoding`)."""

from __future__ import annotations

import math
from typing import Iterator, Sequence

import numpy as np
import onnx_asr

from alumenans.document.speech_table import SpeechTable
from alumenans.i18n import t
from alumenans.models import Speech
from alumenans.transcription import Report, TranscriptionError
from alumenans.transcription.audio import SAMPLE_RATE
from alumenans.transcription.joining import switch

# How long a chunk is, and how much two neighbors share, in seconds. The
# model writes words unreliably for about 1 second at each edge of its
# input, and capitals and punctuation for about 2.
CHUNK_SECONDS = 20.0
OVERLAP_SECONDS = 4.0
# How much silence the chunks keep before the first speech of a recording
# and after the last.
PADDING_SECONDS = 0.3
# How far apart in time two frames of an overlap may be paired when the
# tables are joined.
PAIRING_SECONDS = 0.6
# A recording with less speech than this is not given to the speech model.
_SHORTEST_SPEECH_SECONDS = 0.18


def recognize(
    samples: np.ndarray,
    speech_ranges: Sequence[tuple[float, float]],
    speech: Speech,
    report: Report,
) -> SpeechTable:
    """Recognizes the speech of a recording with the model `speech`.
    Returns the table of the speech model for the recording.
    `speech_ranges` say where the speech is: the silence before the first
    range and after the last is not given to the model, and its frames are
    blank in the table.

    Raises TranscriptionError if the recording has no speech."""

    report(t("transcription.recognising"), 0.0)
    # The package computes the table and has no public way to hand it out:
    # its `recognize` takes the same two steps as `read` below and then
    # keeps only the most probable pieces. The names that begin with an
    # underscore are private to the package, so check them when its version
    # changes.
    model = onnx_asr.load_model(
        speech.onnx_asr,
        speech.model.folder,
        quantization=speech.quantization,
        providers=["CPUExecutionProvider"],
    ).asr
    blank = int(model._blank_idx)
    frame_seconds = model.window_step * model._subsampling_factor
    frame_samples = round(frame_seconds * SAMPLE_RATE)
    frames = math.ceil(len(samples) / frame_samples)
    chunks = plan_chunks(
        frames,
        [(start / frame_seconds, end / frame_seconds) for start, end in speech_ranges],
        chunk=round(CHUNK_SECONDS / frame_seconds),
        overlap=round(OVERLAP_SECONDS / frame_seconds),
        padding=round(PADDING_SECONDS / frame_seconds),
        shortest=round(_SHORTEST_SPEECH_SECONDS / frame_seconds),
    )
    if not chunks:
        raise TranscriptionError(t("transcription.no_speech"))

    def read(low: int, high: int) -> np.ndarray:
        """Returns the table of the model for the frames from `low` to
        `high`, with a row for every frame."""

        fragment = samples[low * frame_samples : high * frame_samples]
        tables, lengths = model._encode(
            *model._preprocessor(fragment[None, :], np.asarray([len(fragment)], dtype=np.int64))
        )
        table = tables[0, : int(lengths[0])][: high - low]
        # The model may give a frame fewer for the end of the recording.
        return np.concatenate([table, _silence(high - low - len(table), table.shape[1], blank)])

    def tables() -> Iterator[tuple[int, np.ndarray]]:
        for index, (low, high) in enumerate(chunks):
            yield low, read(low, high)
            report(t("transcription.recognising"), (index + 1) / len(chunks))

    return SpeechTable.of(
        joined(tables(), frames, blank, round(PAIRING_SECONDS / frame_seconds)),
        model=speech.model.name,
        pieces=tuple(model._vocab[piece] for piece in range(len(model._vocab))),
        blank=blank,
        frame_seconds=frame_seconds,
    )


def plan_chunks(
    frames: int,
    speech_ranges: Sequence[tuple[float, float]],
    *,
    chunk: int,
    overlap: int,
    padding: int,
    shortest: int,
) -> list[tuple[int, int]]:
    """Cuts a recording of `frames` frames into chunks for the speech
    model. Every number is in frames: `speech_ranges` say where the speech
    is, a chunk is `chunk` frames long, and two neighbors share `overlap`
    frames. Returns the first frame of every chunk and the frame after its
    last.

    The chunks cover the recording from `padding` frames before the first
    speech to `padding` frames after the last, and they begin on a fixed
    grid: the cutting does not look at the pauses between. The last chunk
    ends where the speech ends and is as long as the others, so it shares
    more with the chunk before it. A recording that is shorter than a
    chunk is one chunk. A recording with less than `shortest` frames of
    speech has no chunks."""

    ranges = [(start, end) for start, end in speech_ranges if end > start]
    if not ranges or sum(end - start for start, end in ranges) < shortest:
        return []
    low = max(0, math.floor(min(start for start, _ in ranges)) - padding)
    high = min(frames, math.ceil(max(end for _, end in ranges)) + padding)
    if high - low <= chunk:
        return [(low, high)]
    chunks = [(first, first + chunk) for first in range(low, high - chunk, chunk - overlap)]
    return [*chunks, (high - chunk, high)]


def joined(
    tables: Iterator[tuple[int, np.ndarray]],
    frames: int,
    blank: int,
    band: int,
) -> Iterator[np.ndarray]:
    """Joins the tables of the chunks of a recording into its one table,
    which has a row for every one of its `frames` frames. `tables` gives,
    for every chunk in order, its first frame and its table. The table of
    the recording is returned in runs of rows, in order, so that it is
    never whole in memory.

    Where two chunks overlap, `switch` says up to which frame the earlier
    table is kept and from which frame the later one: `band` is how far
    apart it may pair two frames. The frames between those two, and the
    frames outside every chunk, are blank."""

    # How many frames of the recording are returned so far, and the chunk
    # whose rows are not all returned yet.
    done = 0
    earlier: tuple[int, np.ndarray] | None = None
    for low, table in tables:
        if earlier is None:
            yield _silence(low, table.shape[1], blank)
            done = low
        else:
            start, rows = earlier
            end = start + len(rows)
            leave, enter = switch(rows[low - start :], table[: end - low], blank, band)
            # A chunk that lies inside its neighbors may have nothing left.
            leave = max(done, low + leave)
            enter = max(leave, low + enter)
            yield rows[done - start : leave - start]
            yield _silence(enter - leave, table.shape[1], blank)
            done = enter
        earlier = (low, table)
    if earlier is not None:
        start, rows = earlier
        yield rows[done - start :]
        yield _silence(frames - start - len(rows), rows.shape[1], blank)


def _silence(count: int, width: int, blank: int) -> np.ndarray:
    """Returns `count` rows of a table in which nothing is said: the blank
    has a probability of one."""

    rows = np.full((count, width), -np.inf, dtype=np.float32)
    rows[:, blank] = 0.0
    return rows
