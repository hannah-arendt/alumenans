#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The program's files disappeared while it was running.

On a Mac, an app opened straight from Downloads is run by the system from
a temporary copy, which it may remove while the app runs. If the worker's
file is gone when a transcription starts, the user should read what
happened, not an error number.
"""

import tempfile
import unittest
from pathlib import Path

from alumenans.transcription.service import TranscriptionManager
from alumenans import i18n


def setUpModule():
    # These tests check Russian interface messages.
    previous = i18n.get_language()
    i18n.set_language("ru", persist=False)
    globals()["_previous_language"] = previous


def tearDownModule():
    i18n.set_language(_previous_language, persist=False)


class MessageTests(unittest.TestCase):
    def test_the_person_reads_words_not_an_error_number(self):
        with tempfile.TemporaryDirectory() as folder:
            missing_worker = Path(folder) / "transcriber_worker.py"
            manager = TranscriptionManager(missing_worker)
            manager._generation = 1
            manager._state = manager._idle_state()
            manager._run(1, [], "ru", 2)
        state = manager.status()
        self.assertEqual(state["status"], "error")
        self.assertIn("Загрузки", state["error"])
        self.assertIn("Программы", state["error"])
        self.assertNotIn("Errno", state["error"])


if __name__ == "__main__":
    unittest.main()
