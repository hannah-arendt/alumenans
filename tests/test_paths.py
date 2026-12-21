"""Where the app keeps what it writes."""

import os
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


if __name__ == "__main__":
    unittest.main()
