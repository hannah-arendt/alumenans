"""The model records: what makes a model complete, where it lies, and how
it gets there. Nothing here downloads anything."""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from alumenans import i18n, languages, models
from alumenans.anonymization.detectors import GLINER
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
        model = Model("speech", {"someone/speech": ("config.json",), "someone/voices": ("voices.onnx",)})
        self.assertEqual(model.folder, self.home / "speech")
        self.put("speech/config.json")
        self.assertFalse(model.ready())
        self.put("speech/voices.onnx")
        self.assertTrue(model.ready())

    def test_a_download_puts_each_repository_where_the_model_is_looked_for(self):
        def fetched(repository, allow_patterns, local_dir, tqdm_class=None):
            for file in allow_patterns:
                (Path(local_dir) / file).parent.mkdir(parents=True, exist_ok=True)
                (Path(local_dir) / file).touch()

        model = Model("speech", {"someone/speech": ("speech.onnx", "onnx/weights")})
        with patch("huggingface_hub.snapshot_download", side_effect=fetched):
            models.download(model)
        self.assertTrue(model.ready())
        with patch("huggingface_hub.snapshot_download"):
            with self.assertRaises(RuntimeError):
                models.download(Model("absent", {"someone/absent": ("file",)}))

    def test_only_the_missing_models_are_downloaded_and_the_progress_is_reported(self):
        there = Model("there", {"someone/there": ("there.onnx",)})
        absent = Model("absent", {"someone/absent": ("absent.onnx",)})
        self.put("there/there.onnx")

        def fetched(repository, allow_patterns, local_dir, dry_run=False, tqdm_class=None):
            self.assertEqual(repository, "someone/absent")
            if dry_run:
                return [SimpleNamespace(file_size=4_000_000, will_download=True)]
            # As the library does: one bar for the bytes that came over the
            # network, one for those written to the file, one for the files.
            network = tqdm_class(total=4_000_000, unit="B")
            written = tqdm_class(total=4_000_000, unit="B")
            files = tqdm_class(total=1)
            network.update(3_000_000)
            written.update(1_000)
            files.update(1)
            (Path(local_dir) / "absent.onnx").write_bytes(bytes(4_000_000))

        said = []
        with patch("huggingface_hub.snapshot_download", side_effect=fetched):
            models.download_missing([there, absent], lambda message, fraction: said.append((message, fraction)))

        self.assertTrue(absent.ready())
        self.assertEqual(said[0], (i18n.t("models.downloading_part", arrived="0 MB", total="4 MB"), 0.0))
        self.assertEqual(said[-1], (i18n.t("models.downloading_part", arrived="3 MB", total="4 MB"), 0.75))

    def test_without_a_known_size_the_download_reports_no_fraction(self):
        absent = Model("absent", {"someone/absent": ("absent.onnx",)})

        def fetched(repository, allow_patterns, local_dir, dry_run=False, tqdm_class=None):
            if dry_run:
                raise OSError("no answer")
            (Path(local_dir) / "absent.onnx").touch()

        said = []
        with patch("huggingface_hub.snapshot_download", side_effect=fetched), self.assertLogs("alumenans.models", "ERROR"):
            models.download_missing([absent], lambda message, fraction: said.append((message, fraction)))

        self.assertEqual(said[0], (i18n.t("models.megabytes", n=0), None))

    def test_the_partial_files_of_an_interrupted_download_are_deleted(self):
        absent = Model("absent", {"someone/absent": ("onnx/absent.onnx",)})
        left = self.home / "absent/.cache/huggingface/download/onnx/absent.onnx.1a2b3c4d.incomplete"
        self.put("absent/.cache/huggingface/download/onnx/absent.onnx.1a2b3c4d.incomplete")

        def fetched(repository, allow_patterns, local_dir, dry_run=False, tqdm_class=None):
            self.assertFalse(left.exists())
            if dry_run:
                return []
            self.put("absent/onnx/absent.onnx")

        with patch("huggingface_hub.snapshot_download", side_effect=fetched):
            models.download_missing([absent], lambda message, fraction: None)

        self.assertTrue(absent.ready())

    def test_a_failed_download_tells_the_user_that_it_failed_and_then_why(self):
        reports = io.StringIO()
        with (
            patch("alumenans.models.jobs.open_channel", return_value=reports),
            patch("alumenans.models.download_missing", side_effect=OSError("certificate verify failed")),
            self.assertLogs("alumenans.models", "ERROR") as logged,
        ):
            self.assertEqual(models.main([]), 1)

        message = i18n.t("models.failed") + " certificate verify failed"
        self.assertEqual(json.loads(reports.getvalue()), {"type": "error", "message": message})
        self.assertIn("certificate verify failed", logged.output[0])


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
