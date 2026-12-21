"""Where the app keeps what it writes, and how it starts a child process."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alumenans import paths


class DataFolderTests(unittest.TestCase):
    def test_everything_the_app_writes_is_in_one_folder_of_the_user(self):
        with patch.dict(os.environ, {paths.DATA_ENV_VAR: ""}):
            home = paths.data_dir()
        self.assertEqual(home.name, "ALumenans")
        self.assertNotIn(paths.PACKAGE_DIR.parent, [home, *home.parents])
        self.assertEqual(paths.models_home().parent, paths.data_dir())
        self.assertEqual(paths.state_file(".ui-language").parent, paths.data_dir())

    def test_the_variable_names_another_folder(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {paths.DATA_ENV_VAR: folder}):
            self.assertEqual(paths.data_dir(), Path(folder).resolve())
            self.assertEqual(paths.models_home(), Path(folder).resolve() / "models")


class ChildProcessTests(unittest.TestCase):
    def test_a_child_starts_when_the_working_directory_is_gone(self):
        # On a Mac the system may remove the folder the app was started
        # from. A child is given no working directory, and starts anyway.
        if sys.platform == "win32":
            self.skipTest("Windows does not let a working directory be removed")
        before = os.getcwd()
        folder = tempfile.mkdtemp()
        try:
            os.chdir(folder)
            os.rmdir(folder)
            answer = subprocess.run(
                [str(paths.worker_python()), "-c", "import alumenans.paths; print('alive')"],
                env=paths.child_environment(),
                capture_output=True,
                text=True,
                timeout=60,
            )
        finally:
            os.chdir(before)
        self.assertEqual(answer.returncode, 0, answer.stderr[-300:])
        self.assertIn("alive", answer.stdout)


if __name__ == "__main__":
    unittest.main()
