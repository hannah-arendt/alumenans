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
from alumenans.models import Model, once_in


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"ALUMENANS_MODELS": str(self.home)}))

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

    def test_what_an_earlier_version_kept_elsewhere_is_brought_over(self):
        speech = Model("speech", {"someone/speech": ("speech.onnx",)}, formerly=once_in("transcriber/asr"))
        self.put("transcriber/asr/speech.onnx")
        models.bring_over([speech])
        self.assertTrue(speech.ready())
        self.assertFalse((self.home / "transcriber" / "asr").exists())
        # Once there, nothing is moved again.
        self.put("transcriber/asr/speech.onnx")
        models.bring_over([speech])
        self.assertTrue((self.home / "transcriber" / "asr" / "speech.onnx").is_file())

    def test_what_an_earlier_version_left_that_is_of_no_use_is_deleted_once(self):
        cache = self.home / "shared-cache"
        old = (
            "shared-cache/models--urchade--gliner_multi-v2.1/snapshots/abc/model.safetensors",
            "shared-cache/models--microsoft--mdeberta-v3-base/snapshots/abc/spm.model",
        )
        self.put(
            *old,
            "shared-cache/models--somebody--else/snapshots/abc/weights",
            "gliner-multi-v2.1/models--urchade--gliner_multi-v2.1/snapshots/abc/model.safetensors",
            "gliner-multi-v2.1/.locks/models--urchade--gliner_multi-v2.1/abc.lock",
        )
        with patch.dict(os.environ, {"HF_HUB_CACHE": str(cache)}):
            models.bring_over([GLINER])
            # Only the model's own repositories leave the shared cache.
            self.assertEqual([path.name for path in cache.iterdir()], ["models--somebody--else"])
            self.assertEqual(list(GLINER.folder.iterdir()), [])
            # Once the model is there, what another program puts in the
            # same place is not the program's to delete.
            self.put(*old, "gliner-multi-v2.1/onnx/model.onnx", "gliner-multi-v2.1/tokenizer.json")
            models.bring_over([GLINER])
            self.assertEqual(len(list(cache.iterdir())), 3)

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
            "alumenans.models.bring_over"
        ), patch("alumenans.models.subprocess.Popen", side_effect=AssertionError("no download is needed")):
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
