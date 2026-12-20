"""`python -m alumenans` starts the program; with `--self-test` it checks
that a build works instead (`self_test.py`)."""

import os
import sys

# The shortcut starts the program through pythonw, as a window with no
# console. There sys.stdout and sys.stderr are None, and a library that
# prints crashes, often on a thread of its own. Give it somewhere to print.
for _stream in ("stdout", "stderr"):
    if getattr(sys, _stream) is None:
        setattr(sys, _stream, open(os.devnull, "w", encoding="utf-8"))

if sys.argv[1:2] == ["--self-test"]:
    from alumenans.self_test import run
else:
    from alumenans.app import main as run

sys.exit(run())
