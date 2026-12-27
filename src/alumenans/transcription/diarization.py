"""Diarization: telling the voices of a recording apart.

A model turns a stretch of sound into a voice embedding: a vector that is
close to the vectors of other stretches of the same voice. Every word gets
the embedding of a short window around it.

The words are then sorted into speakers by segmental k-means. It is k-means
clustering of the embeddings with one addition: every change of speaker
between two neighbouring words has a cost, because people speak in runs of
words. The objective is the sum of the similarities of the words to the
centroids of their speakers, minus the costs of the changes. Two steps
follow each other until nothing changes: `viterbi_path` finds the speakers
of the words that maximize the objective for the centroids as they are, and
the centroid of every speaker is computed again from the words of that
speaker. This reaches a local maximum, which depends on the centroids at
the start. So the search is run from several starts, and the result with
the largest objective is kept."""

from __future__ import annotations

from typing import Sequence

import numpy as np
import sherpa_onnx

from alumenans import models
from alumenans.i18n import t
from alumenans.text import ends_sentence
from alumenans.transcription import Report, TranscriptionError
from alumenans.transcription.audio import SAMPLE_RATE
from alumenans.transcription.decoding import TimedWord

# The length of the window around a word, in seconds. A shorter window
# holds less of the neighbouring voices.
WINDOW_SECONDS = 1.0
# The time of a word ends where the next word begins, so it includes the
# pause after the word. Only this many seconds from the start of a word
# count as the word when its window is laid.
SPOKEN_SECONDS = 0.4
# A sound shorter than this, in seconds, is not given to the embedding model.
SHORTEST_SOUND_SECONDS = 0.7
# What a change of speaker costs in `viterbi_path`: little after a word
# that ends a sentence, and more inside a sentence. The similarity of a word
# to a speaker is multiplied by SIMILARITY_SCALE before: the cosine
# similarities of two voices differ little, so they are stretched to compare
# with the costs.
INSIDE_SENTENCE_COST = 4.0
AFTER_SENTENCE_COST = 1.0
SIMILARITY_SCALE = 12.0
# The number of starts from which the speakers are searched for.
STARTS = 20
# The most rounds of one search. No round lowers the objective, so a search
# ends by itself unless results with equal objectives follow each other
# forever. The limit is for that case.
ROUNDS = 100


def diarize(samples: np.ndarray, words: Sequence[TimedWord], speaker_count: int, report: Report) -> list[int]:
    """Tells apart the voices of the `speaker_count` people who say the
    `words` of a recording. Returns the speaker of every word, in the
    order of the words. The speakers are numbered from 1 in the order in
    which they first speak.

    Raises TranscriptionError if the words are too few to tell that many
    speakers apart, or if the voices cannot be sorted into that many
    speakers."""

    if speaker_count == 1:
        return [1] * len(words)

    report(t("transcription.separating_speakers"), 0.0)
    extractor = _extractor()
    duration = len(samples) / SAMPLE_RATE
    embeddings: list[np.ndarray | None] = []
    for index, word in enumerate(words):
        embeddings.append(_embedding(extractor, samples, *_window(word, duration)))
        report(t("transcription.separating_speakers"), (index + 1) / len(words))
    return numbered_from_one(assign_speakers(embeddings, _change_costs(words), speaker_count))


def _window(word: TimedWord, duration: float) -> tuple[float, float]:
    """Returns the start and the end of the window around a word, in
    seconds. The middle of the window is the middle of the word, unless
    the window would then reach outside the recording, which is
    `duration` seconds long."""

    middle = word.start + min(word.end - word.start, SPOKEN_SECONDS) / 2
    start = min(max(0.0, middle - WINDOW_SECONDS / 2), max(0.0, duration - WINDOW_SECONDS))
    return start, min(duration, start + WINDOW_SECONDS)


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

    sound = samples[max(0, int(start * SAMPLE_RATE)) : min(len(samples), int(end * SAMPLE_RATE))]
    if len(sound) < int(SHORTEST_SOUND_SECONDS * SAMPLE_RATE):
        return None
    stream = extractor.create_stream()
    stream.accept_waveform(SAMPLE_RATE, sound)
    stream.input_finished()
    if not extractor.is_ready(stream):
        return None
    vector = np.asarray(extractor.compute(stream), dtype=np.float32)
    length = float(np.linalg.norm(vector))
    return vector / length if length else None


def _change_costs(words: Sequence[TimedWord]) -> list[float]:
    """Returns what a change of speaker costs after each word but the
    last. People mostly take over from each other where a sentence ends,
    so the punctuation that the speech model wrote says where a change is
    likely. If the model writes no punctuation, every change costs the same."""

    return [AFTER_SENTENCE_COST if ends_sentence(word.text) else INSIDE_SENTENCE_COST for word in words[:-1]]


def assign_speakers(
    embeddings: Sequence[np.ndarray | None], costs: Sequence[float], speaker_count: int
) -> list[int]:
    """Sorts the words of a recording into `speaker_count` speakers.
    `embeddings` holds the voice embedding of every word, or None for a
    word that has none, and `costs[i]` is what a change of speaker between
    word `i` and word `i + 1` costs. Returns the speaker of every word, as
    a number from 0.

    The words are sorted by segmental k-means, which the docstring of the
    module describes.

    Raises TranscriptionError if fewer words than speakers have an
    embedding, or if the best result leaves a speaker without a word."""

    known = [embedding for embedding in embeddings if embedding is not None]
    if len(known) < speaker_count:
        raise TranscriptionError(t("transcription.too_little_speech"))
    # A word without an embedding gets a vector of zeros. It then resembles
    # every speaker equally, so it takes the speaker that the words around
    # it make cheapest, and it adds nothing to a centroid.
    matrix = np.stack([np.zeros_like(known[0]) if embedding is None else embedding for embedding in embeddings])
    candidates = np.stack(known)
    _, speakers = max(
        (_settled(matrix, _start(candidates, speaker_count, number), costs) for number in range(STARTS)),
        key=lambda result: result[0],
    )
    if len(set(speakers)) < speaker_count:
        raise TranscriptionError(t("transcription.speakers_unreliable"))
    return speakers


def _start(candidates: np.ndarray, speaker_count: int, number: int) -> np.ndarray:
    """Returns the centroids from which search `number` of STARTS
    starts: one row of `candidates` for every speaker. The first is the
    embedding of a word that lies further into the recording the higher
    `number` is. Each next one is the embedding that resembles those
    already chosen least. No random numbers are used, so a recording always
    gets the same starts."""

    chosen = [(2 * number + 1) * len(candidates) // (2 * STARTS)]
    while len(chosen) < speaker_count:
        chosen.append(int((candidates @ candidates[chosen].T).max(axis=1).argmin()))
    return candidates[chosen]


def _settled(matrix: np.ndarray, centroids: np.ndarray, costs: Sequence[float]) -> tuple[float, list[int]]:
    """Runs one search. `matrix` holds the embedding of every word, and
    `centroids` the embedding of every speaker at the start. Returns the
    objective of the result and the speaker of every word."""

    speakers: list[int] = []
    for _ in range(ROUNDS):
        again = viterbi_path((matrix @ centroids.T * SIMILARITY_SCALE).tolist(), costs)
        if again == speakers:
            break
        speakers = again
        centroids = _centroids(matrix, speakers, centroids)
    resemblance = (matrix @ centroids.T * SIMILARITY_SCALE)[np.arange(len(speakers)), speakers].sum()
    changes = sum(cost for cost, one, other in zip(costs, speakers, speakers[1:]) if one != other)
    return float(resemblance) - changes, speakers


def _centroids(matrix: np.ndarray, speakers: Sequence[int], before: np.ndarray) -> np.ndarray:
    """Returns the centroid of every speaker: the average embedding of the
    words of that speaker, as a vector of length 1. `matrix` holds the
    embedding of every word, and `speakers` the speaker of every word. A
    speaker without a word keeps the centroid in `before`."""

    centroids = before.copy()
    said_by = np.asarray(speakers)
    for speaker in range(len(before)):
        total = matrix[said_by == speaker].sum(axis=0)
        length = float(np.linalg.norm(total))
        if length:
            centroids[speaker] = total / length
    return centroids


def viterbi_path(scores: Sequence[Sequence[float]], costs: Sequence[float]) -> list[int]:
    """Returns the most likely sequence of speakers, one for each word.

    `scores[i][k]` says how much word `i` resembles speaker `k`, and
    `costs[i]` is what a change of speaker between word `i` and word
    `i + 1` costs. The sequence returned has the largest objective: the sum
    of its scores, after the cost of every change of speaker is taken off. One word that
    resembles another speaker a little more does not pay for two changes,
    so a monologue stays whole. A short remark in another voice does pay
    for them, and the more easily the cheaper the changes around it are."""

    if not scores:
        return []
    best = [float(value) for value in scores[0]]
    came_from: list[list[int]] = []
    for scored, cost in zip(scores[1:], costs):
        previous_best = max(best)
        previous_index = best.index(previous_best)
        switch = previous_best - cost
        current = []
        choice = []
        for speaker, stay in enumerate(best):
            if switch > stay:
                current.append(switch + float(scored[speaker]))
                choice.append(previous_index)
            else:
                current.append(stay + float(scored[speaker]))
                choice.append(speaker)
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
