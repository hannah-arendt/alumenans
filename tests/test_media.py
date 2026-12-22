"""Media files: which ones may be a recording."""

import tempfile
import unittest
from pathlib import Path

from alumenans import media
from alumenans.media import MediaError


class MediaValidationTests(unittest.TestCase):
    def test_accepts_every_agreed_format_case_insensitively(self):
        with tempfile.TemporaryDirectory() as folder:
            for extension in ("mp3", "WAV", "wma", "MP4", "m4a", "OGG"):
                path = Path(folder, f"interview.{extension}")
                path.touch()
                self.assertEqual(media.validate(path), path.resolve())

    def test_rejects_an_unlisted_format(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "interview.txt")
            path.touch()
            with self.assertRaises(MediaError):
                media.validate(path)

    def test_rejects_a_file_that_is_not_there(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(MediaError):
                media.validate(Path(folder, "interview.m4a"))


if __name__ == "__main__":
    unittest.main()
