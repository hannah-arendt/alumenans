"""The sound of a recording: its files decoded into samples, and the ranges
of the samples in which someone speaks."""

from __future__ import annotations

import re
import subprocess
import threading
from pathlib import Path
from typing import Callable, Sequence

import imageio_ffmpeg
import numpy as np
import onnx_asr

from alumenans import jobs, media, models
from alumenans.i18n import t
from alumenans.transcription import Report, TranscriptionError

# The models take mono sound at this rate, in samples per second.
SAMPLE_RATE = 16_000
# The shortest silence, in seconds, that separates two ranges of speech.
PAUSE_SECONDS = 0.6

# The number of bytes to read from ffmpeg at a time.
_READ_BYTES = 1 << 20
# A line that ffmpeg writes because of -progress: "key=value".
_PROGRESS_LINE = re.compile(r"^[a-z0-9_]+=")


def decode(paths: Sequence[Path], report: Report) -> np.ndarray:
    """Decodes the files of one recording into one array of samples: mono,
    at SAMPLE_RATE, as float32 between -1 and 1. The files follow one
    another without a gap, so a recording in several files is one sound.

    Raises TranscriptionError if a file cannot be decoded or has no sound."""

    total = sum(media.duration(path) or 0.0 for path in paths)
    buffer = PcmBuffer(total)
    for path in paths:
        before = buffer.seconds

        def progressed(seconds: float, before: float = before) -> None:
            fraction = min(1.0, (before + seconds) / total) if total else None
            report(t("transcription.preparing_audio"), fraction)

        _decode_file(path, buffer, progressed)
    return buffer.samples()


class PcmBuffer:
    """Collects 16-bit PCM bytes as float32 samples.

    The array is allocated once, for the expected duration, and every chunk
    of bytes is converted straight into it. A two-hour recording therefore
    takes one float32 array (about 460 MB), and not the bytes and the array
    side by side."""

    def __init__(self, expected_seconds: float) -> None:
        capacity = int(expected_seconds * SAMPLE_RATE * 1.01) + SAMPLE_RATE
        self._samples = np.empty(capacity, dtype="float32")
        self.length = 0
        # The first byte of a sample whose second byte has not arrived yet.
        self._odd = b""

    def write(self, chunk: bytes) -> None:
        data = self._odd + chunk
        usable = len(data) - len(data) % 2
        self._odd = data[usable:]
        if not usable:
            return
        values = np.frombuffer(data[:usable], dtype="<i2")
        end = self.length + len(values)
        if end > len(self._samples):
            # The expected duration was too short: grow by half.
            grown = np.empty(max(end, int(len(self._samples) * 1.5)), dtype="float32")
            grown[: self.length] = self._samples[: self.length]
            self._samples = grown
        np.multiply(values, 1 / 32768.0, out=self._samples[self.length : end], casting="unsafe")
        self.length = end

    def end_file(self) -> None:
        """Ends a file. A byte that is left over is dropped, because a file
        does not end in the middle of a sample."""

        self._odd = b""

    @property
    def seconds(self) -> float:
        return self.length / SAMPLE_RATE

    def samples(self) -> np.ndarray:
        return self._samples[: self.length]


def _decode_file(path: Path, buffer: PcmBuffer, progressed: Callable[[float], None]) -> None:
    """Decodes one file into the buffer. Calls `progressed` from time to
    time with the number of seconds of the file that are decoded so far.

    ffmpeg writes the sound into a pipe and never into a file: a decoded
    interview in a temporary folder would be the conversation unencrypted,
    and a process that is terminated would leave it behind."""

    process = subprocess.Popen(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-vn",
            "-map_metadata",
            "-1",
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "-c:a",
            "pcm_s16le",
            "-f",
            "s16le",
            # The progress and the errors share standard error, so that
            # standard output carries nothing but the sound.
            "-progress",
            "pipe:2",
            "-nostats",
            "pipe:1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=jobs.CREATE_NO_WINDOW,
    )
    errors: list[str] = []
    before = buffer.seconds

    def read_errors() -> None:
        assert process.stderr is not None
        for raw in process.stderr:
            line = raw.decode("utf-8", "replace").strip()
            if not _PROGRESS_LINE.match(line):
                if line:
                    errors.append(line)
                    del errors[:-20]
                continue
            key, _, value = line.partition("=")
            if key == "out_time_us" and value.isdigit():
                progressed(int(value) / 1_000_000)

    # Standard error is read on a thread of its own. Otherwise ffmpeg would
    # fill that pipe and stall, and no more sound would arrive.
    reader = threading.Thread(target=read_errors, daemon=True)
    with process:
        reader.start()
        try:
            assert process.stdout is not None
            while chunk := process.stdout.read1(_READ_BYTES):
                buffer.write(chunk)
        except BaseException:
            process.kill()
            raise
        finally:
            buffer.end_file()
        code = process.wait()
        reader.join(timeout=5)

    if code:
        said = "\n".join(errors)
        if "matches no streams" in said or "does not contain any stream" in said:
            raise TranscriptionError(t("transcription.no_audio_track"))
        detail = errors[-1] if errors else t("transcription.unknown_error")
        raise TranscriptionError(t("transcription.audio_failed", detail=detail))
    if buffer.seconds <= before:
        raise TranscriptionError(t("transcription.audio_empty"))


def speech_ranges(samples: np.ndarray) -> list[tuple[float, float]]:
    """Finds where someone speaks. Returns the ranges of speech in order,
    each as its start and its end in seconds. A silence shorter than
    PAUSE_SECONDS does not end a range."""

    detector = onnx_asr.load_vad("silero", models.SPEECH_FINDER.folder, providers=["CPUExecutionProvider"])
    segments = next(
        detector.segment_batch(
            samples[None, :],
            np.asarray([len(samples)], dtype=np.int64),
            SAMPLE_RATE,
            threshold=0.4,
            neg_threshold=0.25,
            min_speech_duration_ms=100,
            # Longer than the recording: no range is cut for being long.
            max_speech_duration_s=len(samples) / SAMPLE_RATE + 1.0,
            min_silence_duration_ms=PAUSE_SECONDS * 1000,
            speech_pad_ms=0,
        ),
        (),
    )
    return [(start / SAMPLE_RATE, end / SAMPLE_RATE) for start, end in segments if end > start]
