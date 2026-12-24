#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`--self-test` is what CI runs on the installed Windows program and the
unpacked macOS app, so it has to fail loudly and never open a window."""

import importlib.util
import io
import runpy
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from alumenans import self_test


def started(*arguments):
    """The exit code of `python -m alumenans` with these arguments."""

    with patch("sys.argv", ["alumenans", *arguments]):
        try:
            runpy.run_module("alumenans", run_name="__main__")
        except SystemExit as exit:
            return exit.code


class DispatchTests(unittest.TestCase):
    @patch("alumenans.app.main", return_value=0)
    @patch("alumenans.self_test.run", return_value=0)
    def test_the_flag_runs_the_self_test_and_nothing_else(self, run, main):
        self.assertEqual(started("--self-test"), 0)
        run.assert_called_once_with()
        main.assert_not_called()

    @patch("alumenans.app.main", return_value=0)
    @patch("alumenans.self_test.run", return_value=1)
    def test_a_failure_becomes_the_exit_code(self, _run, _main):
        self.assertEqual(started("--self-test"), 1)

    @patch("alumenans.app.main", return_value=0)
    @patch("alumenans.self_test.run", return_value=1)
    def test_without_the_flag_the_program_starts(self, run, main):
        self.assertEqual(started(), 0)
        main.assert_called_once_with()
        run.assert_not_called()


class RunTests(unittest.TestCase):
    def test_a_failing_check_fails_the_run_but_the_rest_still_run(self):
        ran = []

        def broken():
            raise AssertionError("boom")

        def fine():
            ran.append("fine")
            return "detail"

        checks = [("broken", broken), ("fine", fine)]
        with patch.object(self_test, "CHECKS", checks), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self_test.run(), 1)
        self.assertEqual(ran, ["fine"])
        self.assertIn("FAIL  broken", out.getvalue())
        self.assertIn("AssertionError: boom", out.getvalue())
        self.assertIn("ok    fine", out.getvalue())
        self.assertIn("self-test FAILED (1 check(s))", out.getvalue())

    @unittest.skipIf(
        any(importlib.util.find_spec(module) is None for module in self_test.required_modules()),
        "runtime dependencies are not installed",
    )
    def test_the_real_self_test_passes_in_a_complete_environment(self):
        # A checkout on Windows runs on the Visual C++ runtime of the machine,
        # which is exactly what that check refuses in a build.
        checks = [
            (name, check)
            for name, check in self_test.CHECKS
            if not (sys.platform == "win32" and check is self_test._check_cpp_runtime)
        ]
        with patch.object(self_test, "CHECKS", checks), redirect_stdout(io.StringIO()) as out:
            code = self_test.run()
        self.assertEqual(code, 0, out.getvalue())


if __name__ == "__main__":
    unittest.main()
