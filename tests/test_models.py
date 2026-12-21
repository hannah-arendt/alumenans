"""The model records: what makes a model complete, where it lies, and how
it gets there. Nothing here downloads anything."""

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alumenans import languages, models
from alumenans.detection.detectors import GLINER
from alumenans.models import Model


class ModelTests(unittest.TestCase):
    def setUp(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"ALUMENANS_DATA": str(data)}))
        self.home = data / "models"

    def put(self, *paths):
        for path in paths:
            (self.home / path).parent.mkdir(parents=True, exist_ok=True)
            (self.home / path).touch()

    def test_a_model_is_ready_when_all_its_files_are_in_its_folder(self):
        model = Model("speech", {"someone/speech": ("config.json", "speech.onnx")}, {"voices.onnx": "https://x"})
        self.assertEqual(model.folder, self.home / "speech")
        self.put("speech/config.json", "speech/speech.onnx")
        self.assertFalse(model.ready())
        self.put("speech/voices.onnx")
        self.assertTrue(model.ready())

    def test_a_download_puts_each_repository_where_the_model_is_looked_for(self):
        def fetched(repository, allow_patterns, local_dir):
            for file in allow_patterns:
                (Path(local_dir) / file).parent.mkdir(parents=True, exist_ok=True)
                (Path(local_dir) / file).touch()

        said = []
        model = Model("speech", {"someone/speech": ("speech.onnx", "onnx/weights")})
        with patch("huggingface_hub.snapshot_download", side_effect=fetched):
            models.download(model, said.append)
        self.assertTrue(model.ready())
        self.assertEqual(len(said), 1)
        with patch("huggingface_hub.snapshot_download"):
            with self.assertRaises(RuntimeError):
                models.download(Model("absent", {"someone/absent": ("file",)}))

    def test_a_download_cut_short_is_not_taken_for_the_file(self):
        class Response(io.BytesIO):
            headers = {"Content-Length": "10"}

        model = Model("voices", addresses={"voices.onnx": "https://x"})
        with patch("alumenans.models.urllib.request.urlopen", return_value=Response(b"12345")):
            with self.assertRaises(RuntimeError):
                models.download(model)
        self.assertEqual(list(model.folder.iterdir()), [])

    def test_nothing_is_started_when_the_models_are_there(self):
        with patch("alumenans.models.missing", return_value=[]), patch(
            "alumenans.models.subprocess.Popen", side_effect=AssertionError("no download is needed")
        ):
            self.assertIsNone(models.prepare(languages.get("ru")))
            self.assertIsNone(models.prepare())


class LanguageModelsTests(unittest.TestCase):
    def test_a_language_needs_the_shared_models_its_speech_model_and_its_detectors_models(self):
        russian = languages.get("ru")
        needed = models.of(russian)
        self.assertEqual(needed[:2], models.SHARED)
        self.assertIn(russian.speech.model, needed)
        self.assertEqual(len(needed), len({model.name for model in needed}))
        # A model two detectors name is one model.
        twice = languages.Language("xx", {}, detectors=russian.detectors * 2)
        self.assertEqual(len(models.of(twice)), len(needed) - 1)


if __name__ == "__main__":
    unittest.main()
