"""The page's own logic, run: applying what the application tells of an
interview, sending an edit, the player's time across several files, the
client. The tests are in `tests/page/`, written for Node's own test runner,
and this runs them. Nothing is installed for them; without Node on the
machine they are skipped.

They cover what does not need a window. What does, `tools/walk.py` walks
through in a real one."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

from alumenans import languages
from alumenans.paths import RESOURCES
from alumenans.text import bare, normalized

TESTS = sorted(Path(__file__).parent.joinpath("page").glob("*.test.mjs"))
NODE = shutil.which("node")

# Gives the words on stdin in the form in which the page compares them.
COMPARED = """
await import(process.argv[1]);
const {bare, normalized} = await import(process.argv[2]);
let given = "";
for await (const piece of process.stdin) given += piece;
const {words, sameLetters} = JSON.parse(given);
console.log(JSON.stringify(words.map(word => normalized(bare(word), sameLetters))));
"""

# The alphabets of the languages that have packs, and words with signs at
# their edges and inside.
WORDS = [
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ",
    "«Алёна»,",
    "(Well-known...",
    "—",
    "№5,",
]


@unittest.skipUnless(NODE, "Node is not installed")
class PageLogicTests(unittest.TestCase):
    def test_the_page_s_logic(self):
        self.assertTrue(TESTS)
        run = subprocess.run(
            [NODE, "--test", *map(str, TESTS)], capture_output=True, text=True, encoding="utf-8", timeout=120
        )
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_the_page_compares_words_as_the_application_does(self):
        modules = [Path(__file__).parent / "page" / "stand_in.mjs", RESOURCES / "page" / "search.js"]
        for code in languages.codes():
            with self.subTest(language=code):
                language = languages.get(code)
                run = subprocess.run(
                    [NODE, "--input-type=module", "-e", COMPARED, *(path.as_uri() for path in modules)],
                    input=json.dumps({"words": WORDS, "sameLetters": language.same_letters}),
                    capture_output=True, text=True, encoding="utf-8", timeout=120,
                )
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(json.loads(run.stdout), [normalized(bare(word), language) for word in WORDS])


if __name__ == "__main__":
    unittest.main()
