"""Tests of `alumenans.transcription.audio`. The decoding tests run the real
ffmpeg on files that they make."""

import math
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from alumenans.transcription import TranscriptionError
from alumenans.transcription.audio import PcmBuffer, decode


def tone_file(path: Path, seconds: float, rate: int = 44100, channels: int = 2) -> None:
    """Writes a tone in a format that has to be converted."""

    with wave.open(str(path), "wb") as target:
        target.setnchannels(channels)
        target.setsampwidth(2)
        target.setframerate(rate)
        frames = bytearray()
        for index in range(int(seconds * rate)):
            value = int(8000 * math.sin(2 * math.pi * 440 * index / rate))
            frames += struct.pack("<h", value) * channels
        target.writeframes(bytes(frames))


class DecodeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.reported: list[float | None] = []

    def report(self, message: str, fraction: float | None) -> None:
        self.reported.append(fraction)

    def test_a_recording_becomes_16_khz_mono_samples(self):
        source = self.folder / "interview.wav"
        tone_file(source, 1.5)

        samples = decode([source], self.report)

        self.assertEqual(str(samples.dtype), "float32")
        self.assertAlmostEqual(len(samples) / 16000, 1.5, delta=0.02)
        self.assertGreater(float(abs(samples).max()), 0.1)
        self.assertLessEqual(float(abs(samples).max()), 1.0)
        # The decoded sound is never written to a file.
        self.assertEqual(sorted(item.name for item in self.folder.iterdir()), ["interview.wav"])

    def test_the_files_of_a_recording_follow_one_another(self):
        first, second = self.folder / "part1.wav", self.folder / "part2.wav"
        tone_file(first, 1.0)
        tone_file(second, 0.5, rate=8000, channels=1)

        samples = decode([first, second], self.report)

        self.assertAlmostEqual(len(samples) / 16000, 1.5, delta=0.02)

    def test_the_progress_is_a_fraction_of_all_the_files(self):
        first, second = self.folder / "part1.wav", self.folder / "part2.wav"
        tone_file(first, 1.0)
        tone_file(second, 1.0)

        decode([first, second], self.report)

        self.assertTrue(self.reported)
        self.assertEqual(self.reported, sorted(self.reported))
        self.assertAlmostEqual(self.reported[-1], 1.0, delta=0.05)

    def test_a_file_that_holds_no_sound_is_refused(self):
        source = self.folder / "notes.wav"
        source.write_bytes(b"this is not a recording at all" * 100)

        with self.assertRaises(TranscriptionError):
            decode([source], self.report)


class PcmBufferTests(unittest.TestCase):
    def test_a_sample_that_arrives_in_two_chunks_is_put_together(self):
        buffer = PcmBuffer(0.0)
        raw = (16384).to_bytes(2, "little", signed=True) * 3
        buffer.write(raw[:3])
        buffer.write(raw[3:])

        self.assertEqual(buffer.length, 3)
        self.assertEqual([float(value) for value in buffer.samples()], [0.5, 0.5, 0.5])

    def test_the_buffer_grows_when_the_recording_is_longer_than_expected(self):
        buffer = PcmBuffer(0.0)
        buffer.write(b"\x00\x40" * 40000)

        self.assertEqual(buffer.length, 40000)


if __name__ == "__main__":
    unittest.main()
