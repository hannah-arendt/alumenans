#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The response from the system file-selection dialog.

pywebview responds differently depending on the system: the save dialog
returns a single string, while choosing a file or folder returns a
sequence of paths. A string can be iterated like a sequence, so the bug
goes unnoticed: `selected[0]` gives not the first path but the first
character.

On Windows this never showed up — a list always comes back there. On the
Mac the first character of an absolute path is "/", and the program tried
to write the transcript to the root of the disk. The person saw
"[Errno 17] File exists: '/'" — a message from which the cause can't be
guessed.
"""

import unittest

from pathlib import Path


from alumenans.window import chosen_path, chosen_paths


class ChosenPathTests(unittest.TestCase):
    def test_a_sequence_gives_its_first_path(self):
        self.assertEqual(
            chosen_path(("D:/Загрузки/расшифровка.txt",)),
            Path("D:/Загрузки/расшифровка.txt"),
        )

    def test_several_files_all_come_through(self):
        paths = chosen_paths(["/дом/один.txt", "/дом/два.txt"])
        self.assertEqual([p.name for p in paths], ["один.txt", "два.txt"])

    def test_a_string_never_becomes_many_paths(self):
        paths = chosen_paths("/дом/один.txt")
        self.assertEqual(len(paths), 1)

    def test_a_path_object_is_accepted(self):
        self.assertEqual(chosen_path(Path("/tmp/файл.txt")), Path("/tmp/файл.txt"))

    def test_cancelling_gives_nothing(self):
        for empty in (None, "", (), []):
            with self.subTest(empty=empty):
                self.assertIsNone(chosen_path(empty))
                self.assertEqual(chosen_paths(empty), [])


if __name__ == "__main__":
    unittest.main()
