"""Speech recognition: from the samples of a recording to its words.

The recording is cut into chunks of about 20 seconds, at pauses where there
are pauses. The speech model reads each chunk on its own, and the words of
the chunks are then joined."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Iterable, Sequence

import numpy as np
import onnx_asr

from alumenans.i18n import t
from alumenans.models import Speech
from alumenans.text import letters
from alumenans.transcription import Report, TranscriptionError
from alumenans.transcription.audio import PAUSE_SECONDS, SAMPLE_RATE
from alumenans.transcription.decoding import TimedWord, recognized_words

# How long a chunk should be, and the limits of its length, in seconds.
TARGET_SECONDS = 20.0
MINIMUM_SECONDS = 16.0
MAXIMUM_SECONDS = 24.0
# How much two chunks share when no pause is near and the cut goes through
# speech.
OVERLAP_SECONDS = 1.2
# How much of a pause a chunk keeps on each side of its speech.
PADDING_SECONDS = 0.3
# A range of speech or a chunk shorter than this is ignored.
_NEGLIGIBLE_SECONDS = 0.08
# A chunk shorter than this is not given to the speech model.
_SHORTEST_CHUNK_SECONDS = 0.18


@dataclass(frozen=True)
class AudioChunk:
    start: float
    end: float


def recognize(
    samples: np.ndarray,
    speech_ranges: Sequence[tuple[float, float]],
    speech: Speech,
    report: Report,
) -> list[TimedWord]:
    """Recognizes the speech of a recording with the model `speech`.
    Returns the words in the order in which they are said.

    Raises TranscriptionError if the recording has no speech."""

    report(t("transcription.recognising"), 0.0)
    # The words are read from the model's whole table (see `decoding`).
    # The package computes the table and has no public way to hand it out:
    # its `recognize` takes the same two steps as the loop below and then
    # keeps only the chosen pieces. The names that begin with an underscore
    # are private to the package, so check them when its version changes.
    model = onnx_asr.load_model(
        speech.onnx_asr,
        speech.model.folder,
        quantization=speech.quantization,
        providers=["CPUExecutionProvider"],
    ).asr
    chunks = plan_chunks(len(samples) / SAMPLE_RATE, speech_ranges)
    if not chunks:
        raise TranscriptionError(t("transcription.no_speech"))

    words: list[list[TimedWord]] = []
    for index, chunk in enumerate(chunks):
        first = max(0, int(chunk.start * SAMPLE_RATE))
        last = min(len(samples), int(chunk.end * SAMPLE_RATE))
        fragment = samples[first:last]
        words.append([])
        if len(fragment) >= int(_SHORTEST_CHUNK_SECONDS * SAMPLE_RATE):
            tables, lengths = model._encode(
                *model._preprocessor(fragment[None, :], np.asarray([len(fragment)], dtype=np.int64))
            )
            words[-1] = recognized_words(
                tables[0, : int(lengths[0])],
                model._vocab,
                model._blank_idx,
                frame_seconds=model.window_step * model._subsampling_factor,
                chunk_start=first / SAMPLE_RATE,
                chunk_end=last / SAMPLE_RATE,
            )
        report(t("transcription.recognising"), (index + 1) / len(chunks))
    return glue_chunk_words(chunks, words)


def plan_chunks(duration: float, speech_ranges: Iterable[tuple[float, float]]) -> list[AudioChunk]:
    """Cuts a recording of `duration` seconds into chunks for the speech
    model. `speech_ranges` say where the speech is.

    A chunk ends at the pause that is nearest to TARGET_SECONDS, if a pause
    lies between MINIMUM_SECONDS and MAXIMUM_SECONDS. Otherwise the cut goes
    through speech, and the next chunk begins OVERLAP_SECONDS earlier."""

    duration = max(0.0, float(duration))
    ranges: list[tuple[float, float]] = []
    for raw_start, raw_end in sorted(speech_ranges):
        start = min(duration, max(0.0, float(raw_start)))
        end = min(duration, max(start, float(raw_end)))
        if end - start < _NEGLIGIBLE_SECONDS:
            continue
        if ranges and start - ranges[-1][1] < PAUSE_SECONDS:
            ranges[-1] = (ranges[-1][0], max(ranges[-1][1], end))
        else:
            ranges.append((start, end))
    if not ranges:
        return []

    content_start = max(0.0, ranges[0][0] - PADDING_SECONDS)
    content_end = min(duration, ranges[-1][1] + PADDING_SECONDS)
    gaps = [(left[1], right[0]) for left, right in zip(ranges, ranges[1:]) if right[0] - left[1] >= PAUSE_SECONDS]

    chunks: list[AudioChunk] = []
    cursor = content_start
    while content_end - cursor > MAXIMUM_SECONDS:
        remaining = content_end - cursor
        desired_length = min(TARGET_SECONDS, max(MINIMUM_SECONDS, remaining - MINIMUM_SECONDS))
        desired_cut = cursor + desired_length
        candidates = []
        for gap_start, gap_end in gaps:
            midpoint = (gap_start + gap_end) / 2
            chunk_end = min(midpoint, gap_start + PADDING_SECONDS)
            next_start = max(midpoint, gap_end - PADDING_SECONDS)
            if chunk_end - cursor < MINIMUM_SECONDS / 2:
                continue
            if not cursor + MINIMUM_SECONDS <= midpoint <= cursor + MAXIMUM_SECONDS:
                continue
            if content_end - next_start < MINIMUM_SECONDS / 2:
                continue
            candidates.append((abs(midpoint - desired_cut), midpoint, chunk_end, next_start))

        if candidates:
            _, _, chunk_end, next_start = min(candidates)
            chunks.append(AudioChunk(cursor, chunk_end))
            cursor = next_start
            continue

        chunk_end = min(content_end, cursor + desired_length)
        chunks.append(AudioChunk(cursor, chunk_end))
        cursor = max(cursor, chunk_end - OVERLAP_SECONDS)

    if content_end - cursor >= _NEGLIGIBLE_SECONDS:
        chunks.append(AudioChunk(cursor, content_end))
    return chunks


# Two chunks that overlap have both heard the overlap, and the words are
# taken from the earlier one up to some place and from the later one after
# it. Next to a cut through speech the model's words are unreliable: the
# word at the very edge is a fragment, and the model times the words of
# the last and the first second of a chunk towards the inside of the chunk,
# so that the two chunks place one word up to about half a second apart.

# How far apart the two chunks may time a word that is the same word.
SEAM_TIME_TOLERANCE = 0.6
# How far outside the overlap a word may lie and still be looked at.
SEAM_MARGIN = 0.5


def glue_chunk_words(
    chunks: Sequence[AudioChunk],
    words: Sequence[Sequence[TimedWord]],
) -> list[TimedWord]:
    """The words of the recording, from the words recognized in each of its
    chunks. Chunks that meet at a pause keep all their words; where two
    overlap, the words of the overlap are taken once."""

    first = [0] * len(chunks)
    last = [len(chunk_words) for chunk_words in words]
    for index, (earlier, later) in enumerate(zip(chunks, chunks[1:])):
        if later.start < earlier.end:
            last[index], first[index + 1] = _overlap_cut(words[index], words[index + 1], later.start, earlier.end)
    return [word for index, chunk_words in enumerate(words) for word in chunk_words[first[index] : last[index]]]


def _midpoint(word: TimedWord) -> float:
    return (word.start + word.end) / 2


def _overlap_cut(
    earlier: Sequence[TimedWord],
    later: Sequence[TimedWord],
    low: float,
    high: float,
) -> tuple[int, int]:
    """Where to pass from one chunk to the next in their overlap, from
    `low` to `high`: how many words of the earlier chunk to keep, and how
    many of the later chunk to leave out.

    The place is a word both chunks wrote, at about the same time: the
    earlier chunk keeps everything up to it, the later chunk everything
    after. Of such words, one in the middle of the longest run the chunks
    agree on, and then the one nearest the middle of the overlap.

    Where the chunks share no word, each keeps the words on its side of
    the middle of the overlap, without the fragment at its own edge."""

    middle = (low + high) / 2
    tail = [
        place for place, word in enumerate(earlier) if _midpoint(word) >= low - SEAM_MARGIN and letters(word.text)
    ]
    head = [
        place for place, word in enumerate(later) if _midpoint(word) <= high + SEAM_MARGIN and letters(word.text)
    ]
    runs = SequenceMatcher(
        None,
        [letters(earlier[place].text) for place in tail],
        [letters(later[place].text) for place in head],
        autojunk=False,
    ).get_matching_blocks()
    common = []
    for run in runs:
        for offset in range(run.size):
            ours, theirs = tail[run.a + offset], head[run.b + offset]
            if abs(earlier[ours].start - later[theirs].start) <= SEAM_TIME_TOLERANCE:
                depth = min(offset, run.size - 1 - offset)
                common.append((-depth, abs(_midpoint(earlier[ours]) - middle), ours, theirs))
    if common:
        _, _, ours, theirs = min(common)
        return ours + 1, theirs + 1

    kept = sum(1 for word in earlier if _midpoint(word) < middle)
    left_out = sum(1 for word in later if _midpoint(word) < middle)
    # The model marks a word that the edge of the chunk cut with dots.
    if kept == len(earlier) and earlier and earlier[-1].text.endswith(".."):
        kept -= 1
    if not left_out and later and later[0].text.startswith(".."):
        left_out = 1
    return kept, left_out
