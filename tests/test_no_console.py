"""Launching without a console.

The shortcut opens the program via pythonw, as a window with no console.
There sys.stdout and sys.stderr are None, and any attempt to print dies
with an error, often inside someone else's library, on its own thread.
"""

import subprocess
import sys
import textwrap
import unittest

from alumenans.paths import PACKAGE_DIR


class NoConsoleTests(unittest.TestCase):
    def test_the_program_survives_missing_streams(self):
        """A real start in a separate process, where the streams are absent,
        with a stand-in for the program that only prints."""

        code = textwrap.dedent(
            """
            import runpy
            import sys
            sys.stdout = None
            sys.stderr = None
            sys.path.insert(0, %r)
            from alumenans import app

            def main():
                print("printing does not crash")
                print("nor to stderr", file=sys.stderr)
                return 0

            app.main = main
            sys.argv = ["alumenans"]
            runpy.run_module("alumenans", run_name="__main__")
            """
        ) % str(PACKAGE_DIR.parent)
        answer = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=180)
        self.assertEqual(answer.returncode, 0, answer.stderr[-800:])


if __name__ == "__main__":
    unittest.main()
