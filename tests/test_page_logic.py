"""The page's own logic, run: applying what the application tells of an
interview, sending an edit, the player's time across several files, the
client. The tests are in `tests/page/`, written for Node's own test runner,
and this runs them. Nothing is installed for them; without Node on the
machine they are skipped.

They cover what does not need a window. What does, `tools/walk.py` walks
through in a real one."""

import shutil
import subprocess
import unittest
from pathlib import Path

TESTS = sorted(Path(__file__).parent.joinpath("page").glob("*.test.mjs"))
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "Node is not installed")
class PageLogicTests(unittest.TestCase):
    def test_the_page_s_logic(self):
        self.assertTrue(TESTS)
        run = subprocess.run(
            [NODE, "--test", *map(str, TESTS)], capture_output=True, text=True, encoding="utf-8", timeout=120
        )
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()
