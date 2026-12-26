"""Tests of `alumenans.jobs`: a job follows a child process, here a
stand-in script, from its start to its end."""

import os
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from alumenans import jobs
from alumenans.i18n import t
from alumenans.jobs import Ended, Job


# The child. Its first argument says how it behaves.
CHILD = r'''
import json
import sys
import time

how = sys.argv[1]


def say(**event):
    print(json.dumps(event), flush=True)


say(type="progress", message="Listening", fraction=0.5)

# Libraries talk on stderr, sometimes a lot: the job must keep reading it.
if how == "chatty":
    for number in range(20000):
        print(f"warning {number}: something a library says", file=sys.stderr)
    sys.stderr.flush()

if how == "backwards":
    say(type="progress", message="Again", fraction=0.2)

if how == "cut-off":
    sys.stdout.write('{"type": "result", "transcript": {"text": "cut')
    sys.stdout.flush()
    sys.exit(0)

if how == "failing":
    print("RuntimeError: the model file is damaged", file=sys.stderr, flush=True)
    sys.exit(1)

if how == "explaining":
    say(type="error", message="There is no speech in the recording.")
    print("something a library says", file=sys.stderr, flush=True)
    sys.exit(1)

if how == "bad-arguments":
    # What the argument parser does with an option it does not know.
    sys.exit(2)

if how == "slow":
    time.sleep(60)

if how != "silent":
    say(type="result", transcript={"text": "Speaker 1: Test."})
'''


class JobTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.child = Path(self.temporary.name) / "child.py"
        self.child.write_text(CHILD, encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def started(self, how: str):
        """Starts a job with the stand-in child. Returns the job and a
        queue that gets how the job ended."""

        job = Job([str(self.child), how])
        ends: queue.Queue = queue.Queue()
        job.start(ends.put)
        self.addCleanup(job.close)
        return job, ends

    def run_to_the_end(self, how: str, timeout=20) -> tuple[Job, Ended]:
        job, ends = self.started(how)
        return job, ends.get(timeout=timeout)

    def test_a_job_collects_the_progress_and_the_result(self):
        before = time.time()
        job, end = self.run_to_the_end("well")

        self.assertEqual(end, Ended("done", {"type": "result", "transcript": {"text": "Speaker 1: Test."}}))
        snapshot = job.progress()
        self.assertEqual((snapshot["message"], snapshot["fraction"]), ("Listening", 0.5))
        self.assertGreaterEqual(snapshot["started_at"], before)
        self.assertEqual(set(snapshot), {"message", "fraction", "started_at"})

    def test_a_job_without_a_result_is_done_too(self):
        _, end = self.run_to_the_end("silent")

        self.assertEqual(end, Ended("done"))

    def test_a_talkative_stderr_does_not_stall_the_child(self):
        _, end = self.run_to_the_end("chatty")

        self.assertEqual(end.status, "done")
        self.assertEqual(end.result["transcript"]["text"], "Speaker 1: Test.")

    def test_a_result_that_is_cut_off_is_not_a_result(self):
        _, end = self.run_to_the_end("cut-off")

        self.assertEqual(end, Ended("done"))

    def test_stderr_explains_a_failure(self):
        _, end = self.run_to_the_end("failing")

        self.assertEqual(end.status, "failed")
        self.assertIn("the model file is damaged", end.error)

    def test_the_childs_own_error_message_is_the_reason(self):
        _, end = self.run_to_the_end("explaining")

        self.assertEqual(end, Ended("failed", error="There is no speech in the recording."))

    def test_exit_code_2_is_a_failure_not_a_stop(self):
        _, end = self.run_to_the_end("bad-arguments")

        self.assertEqual(end.status, "failed")

    def test_the_fraction_never_decreases(self):
        job, end = self.run_to_the_end("backwards")

        self.assertEqual(end.status, "done")
        self.assertEqual(job.progress(), {**job.progress(), "message": "Again", "fraction": 0.5})

    def test_closing_a_running_job_ends_its_process(self):
        job, ends = self.started("slow")
        deadline = time.monotonic() + 10
        while job.progress()["fraction"] is None and time.monotonic() < deadline:
            time.sleep(0.01)
        process = job._process

        job.close()

        self.assertEqual(ends.get(timeout=10), Ended("stopped"))
        self.assertIsNotNone(process.poll())

    def test_a_job_closed_before_it_starts_runs_nothing(self):
        job = Job([str(self.child), "well"])
        ends: queue.Queue = queue.Queue()

        job.close()
        job.start(ends.put)

        self.assertEqual(ends.get(timeout=10), Ended("stopped"))
        self.assertIsNone(job._process)

    def test_closing_a_job_that_has_ended_changes_nothing(self):
        job, end = self.run_to_the_end("well")

        job.close()
        job.close()

        self.assertEqual(end.status, "done")

    def test_a_job_that_cannot_start_says_why_in_words(self):
        # On a Mac, an app opened straight from Downloads is run by the
        # system from a temporary copy, which it may remove while the app
        # runs. The interpreter is then gone when a job starts.
        gone = Path(self.temporary.name) / "bin" / "python"
        with patch("alumenans.jobs.python", return_value=gone), self.assertLogs("alumenans.jobs", "ERROR"):
            _, end = self.run_to_the_end("well")

        self.assertEqual(end, Ended("failed", error=t("jobs.files_unavailable")))

    def test_a_job_that_cannot_be_followed_still_ends(self):
        with patch.object(Job, "_follow", side_effect=RuntimeError("no thread can be started")):
            with self.assertLogs("alumenans.jobs", "ERROR"):
                _, end = self.run_to_the_end("well")

        self.assertEqual(end, Ended("failed"))

    def test_a_callback_that_raises_is_logged(self):
        job = Job([str(self.child), "silent"])
        called = queue.Queue()

        def ended(end):
            called.put(end)
            raise RuntimeError("the owner failed")

        with self.assertLogs("alumenans.jobs", "ERROR"):
            job.start(ended)
            called.get(timeout=20)
            deadline = time.monotonic() + 5
            while any(thread.name == "job" for thread in threading.enumerate()) and time.monotonic() < deadline:
                time.sleep(0.01)


# A child that reports through the private channel while libraries print.
CHANNEL_CHILD = r'''
import os
from alumenans import jobs

reporter = jobs.Reporter(jobs.open_channel())
print("a library talking through Python")
os.write(1, b"a native library writing to descriptor 1\n")
reporter.result(transcript={"text": "Меня зовут Мария."})
'''


class ChannelTests(unittest.TestCase):
    def test_what_a_library_prints_cannot_land_in_a_report(self):
        import json
        import subprocess

        answer = subprocess.run(
            [sys.executable, "-c", CHANNEL_CHILD],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=jobs.environment(),
            timeout=60,
        )

        self.assertEqual(answer.returncode, 0, answer.stderr)
        lines = answer.stdout.splitlines()
        self.assertEqual(len(lines), 1, answer.stdout)
        self.assertEqual(json.loads(lines[0])["transcript"]["text"], "Меня зовут Мария.")
        self.assertIn("a library talking through Python", answer.stderr)
        self.assertIn("a native library writing to descriptor 1", answer.stderr)


class ChildStartTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "symlinked interpreters are a POSIX venv thing")
    def test_a_venv_symlink_is_not_followed(self):
        """In a venv, python is a symlink to the base interpreter.

        Following it starts child processes outside the venv, without its
        packages: `make run` failed with "No module named 'natasha'"."""

        with tempfile.TemporaryDirectory() as folder:
            link = Path(folder) / "bin" / "python"
            link.parent.mkdir()
            link.symlink_to(sys.executable)
            with patch("alumenans.jobs.sys.executable", str(link)):
                self.assertEqual(jobs.python(), link)

    def test_a_child_can_import_the_package_and_writes_utf8(self):
        environment = jobs.environment({})

        self.assertEqual(Path(environment["PYTHONPATH"]), Path(jobs.__file__).resolve().parent.parent)
        self.assertEqual((environment["PYTHONUTF8"], environment["PYTHONIOENCODING"]), ("1", "utf-8"))


if __name__ == "__main__":
    unittest.main()
