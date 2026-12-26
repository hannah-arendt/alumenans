"""Diarization: telling the voices of a recording apart.

Short windows are laid over the speech, one every half second. A model
turns each window into a voice embedding: a vector that is close to the
vectors of other windows of the same voice. Clustering sorts the embeddings
into as many groups as there are speakers, and so gives every window a
speaker. That labelling looks at each window alone, so a single window in
the middle of a monologue may land with the wrong speaker. A second pass
(`viterbi_path`) therefore looks at the windows as a sequence."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np
import sherpa_onnx

from alumenans import models
from alumenans.i18n import t
from alumenans.transcription import Report, TranscriptionError
from alumenans.transcription.audio import SAMPLE_RATE

# The length of a window and the step from one window to the next, in
# seconds. The step is shorter than the window, so that windows overlap: the
# denser they are, the more precisely a change of speaker is placed.
WINDOW_SECONDS = 1.5
HOP_SECONDS = 0.5
# The embedding model needs at least this much sound.
MINIMUM_WINDOW_SECONDS = 0.8
# What a change of speaker costs in `viterbi_path`, and the factor by which
# the similarities are multiplied before. The cosine similarities of two
# voices differ little, so they are stretched to compare with the penalty.
SWITCH_PENALTY = 1.6
SIMILARITY_SCALE = 12.0


@dataclass(frozen=True)
class DiarizedSpan:
    """A stretch of the recording, in seconds, in which one speaker is heard."""

    start: float
    end: float
    speaker: int


def diarize(
    samples: np.ndarray,
    speech_ranges: Sequence[tuple[float, float]],
    speaker_count: int,
    report: Report,
) -> list[DiarizedSpan]:
    """Tells apart the voices of the `speaker_count` people who speak in a
    recording. Returns spans that follow one another in time. The speakers
    are numbered from 1 in the order in which they are first heard.

    Raises TranscriptionError if the recording has no speech, or if the
    voices cannot be sorted into that many speakers."""

    duration = len(samples) / SAMPLE_RATE
    if speaker_count == 1:
        return [DiarizedSpan(0.0, duration, 1)]

    report(t("transcription.separating_speakers"), 0.0)
    windows = _windows(speech_ranges, duration)
    if not windows:
        raise TranscriptionError(t("transcription.no_speech"))
    extractor = _extractor()
    embedded: list[tuple[float, float]] = []
    vectors: list[np.ndarray] = []
    for index, (start, end) in enumerate(windows):
        vector = _embedding(extractor, samples, start, end)
        if vector is not None:
            embedded.append((start, end))
            vectors.append(vector)
        report(t("transcription.separating_speakers"), (index + 1) / len(windows))

    labels = _smoothed(vectors, _clustered(vectors, speaker_count), speaker_count)
    return spans_of(embedded, numbered_from_one(labels))


def _windows(speech_ranges: Sequence[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    """Returns overlapping windows over the speech. Silence gets none: its
    embedding says nothing about a voice."""

    windows: list[tuple[float, float]] = []
    for start, end in speech_ranges:
        position = start
        while position < end - 0.3:
            windows.append((max(0.0, position), min(duration, position + WINDOW_SECONDS)))
            position += HOP_SECONDS
    return windows


def _extractor():
    """Loads the model that computes voice embeddings."""

    config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
        model=str(models.VOICES.folder / models.VOICE_FILE),
        # 0 leaves the number of threads to ONNX Runtime, as for the speech
        # model. Without it sherpa-onnx uses one thread.
        num_threads=0,
        provider="cpu",
    )
    if not config.validate():
        raise TranscriptionError(t("transcription.embedding_failed"))
    return sherpa_onnx.SpeakerEmbeddingExtractor(config)


def _embedding(extractor, samples: np.ndarray, start: float, end: float) -> np.ndarray | None:
    """Returns the voice embedding of the sound from `start` to `end`, as a
    vector of length 1. Returns None if the model cannot compute one."""

    # A window that the end of the recording cut short begins earlier.
    start = max(0.0, min(start, end - MINIMUM_WINDOW_SECONDS))
    sound = samples[max(0, int(start * SAMPLE_RATE)) : min(len(samples), int(end * SAMPLE_RATE))]
    if len(sound) < int(0.7 * SAMPLE_RATE):
        return None
    stream = extractor.create_stream()
    stream.accept_waveform(SAMPLE_RATE, sound)
    stream.input_finished()
    if not extractor.is_ready(stream):
        return None
    vector = np.asarray(extractor.compute(stream), dtype=np.float32)
    length = float(np.linalg.norm(vector))
    return vector / length if length else None


def _clustered(vectors: Sequence[np.ndarray], speaker_count: int) -> list[int]:
    """Sorts the embeddings into `speaker_count` groups. Returns the group
    of each embedding, as a number from 0."""

    if len(vectors) < speaker_count:
        raise TranscriptionError(t("transcription.too_little_speech"))
    clustering = sherpa_onnx.FastClustering(sherpa_onnx.FastClusteringConfig(num_clusters=speaker_count, threshold=0.5))
    labels = [int(label) for label in clustering(np.stack(vectors).astype(np.float32))]
    if len(set(labels)) != speaker_count:
        raise TranscriptionError(t("transcription.speakers_unreliable"))
    return labels


def _smoothed(vectors: Sequence[np.ndarray], labels: Sequence[int], speaker_count: int) -> list[int]:
    """Returns the speaker of each window after the second pass. Each
    window is compared with the average embedding of every speaker, and
    `viterbi_path` chooses the sequence of speakers."""

    centroids = []
    for speaker in range(speaker_count):
        centroid = np.mean([vector for vector, label in zip(vectors, labels) if label == speaker], axis=0)
        centroids.append(centroid / float(np.linalg.norm(centroid)))
    similarities = np.stack(vectors) @ np.stack(centroids).T
    return viterbi_path((similarities * SIMILARITY_SCALE).tolist())


def viterbi_path(scores: Sequence[Sequence[float]], *, switch_penalty: float = SWITCH_PENALTY) -> list[int]:
    """Returns the most likely sequence of speakers, one for each window.

    `scores[i][k]` says how much window `i` resembles speaker `k`. The
    sequence returned has the largest sum of scores, after `switch_penalty`
    is taken off for every change of speaker. One window that resembles
    another speaker a little more does not pay for two changes, so a
    monologue stays whole. A short remark in another voice does pay for
    them, because several windows in a row resemble that voice."""

    if not scores:
        return []
    voices = len(scores[0])
    if voices <= 1:
        return [0] * len(scores)

    best = [float(value) for value in scores[0]]
    came_from: list[list[int]] = []
    for frame in scores[1:]:
        previous_best = max(best)
        previous_index = best.index(previous_best)
        current = []
        choice = []
        for voice in range(voices):
            stay = best[voice]
            switch = previous_best - switch_penalty
            if switch > stay:
                current.append(switch + float(frame[voice]))
                choice.append(previous_index)
            else:
                current.append(stay + float(frame[voice]))
                choice.append(voice)
        best = current
        came_from.append(choice)

    path = [best.index(max(best))]
    for choice in reversed(came_from):
        path.append(choice[path[-1]])
    path.reverse()
    return path


def numbered_from_one(labels: Sequence[int]) -> list[int]:
    """Numbers the speakers from 1 in the order in which they first appear."""

    numbers = {label: number for number, label in enumerate(dict.fromkeys(labels), start=1)}
    return [numbers[label] for label in labels]


def spans_of(windows: Sequence[tuple[float, float]], speakers: Sequence[int]) -> list[DiarizedSpan]:
    """Joins neighbouring windows of one speaker into spans.

    Where the speaker changes, one span ends and the next begins halfway
    between the end of the last window of the one speaker and the start of
    the first window of the other. The windows cannot say more exactly
    where the change is."""

    spans: list[DiarizedSpan] = []
    start = windows[0][0]
    for index in range(1, len(windows)):
        if speakers[index] != speakers[index - 1]:
            edge = (windows[index - 1][1] + windows[index][0]) / 2
            spans.append(DiarizedSpan(start, edge, speakers[index - 1]))
            start = edge
    spans.append(DiarizedSpan(start, windows[-1][1], speakers[-1]))
    return spans
