"""The recording languages: the packs, and the line between them and the
code that must work for any language."""

import ast
import pkgutil
import re
import unittest

from alumenans import file_names, languages, lexicon, models
from alumenans.paths import PACKAGE_DIR, RESOURCES
from alumenans.text import key

# Files outside the packs and the interface catalogs that still hold text
# of a language in their strings. Each unit of the language-packs work
# takes files out of this list; the last one deletes it.
STILL_TO_CLEAN = {
    "self_test.py",
}
# The same for the page's script: the number of its lines that do.
PAGE_LINES_STILL_TO_CLEAN = 2


def _foreign(text: str) -> bool:
    """Whether the text has a letter that is not ASCII. Dashes, quotation
    marks and other signs are not letters."""

    return any(character.isalpha() and not character.isascii() for character in text)


def _strings_with_foreign_letters(source: str) -> list[str]:
    """The string literals of a Python file, docstrings aside, that hold a
    letter that is not ASCII."""

    tree = ast.parse(source)
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
        and _foreign(node.value)
    ]


class PackTests(unittest.TestCase):
    def test_a_language_is_found_by_its_code(self):
        self.assertEqual(languages.get("ru").code, "ru")
        for code in ("xx", "", "../ru", "ru.x"):
            with self.subTest(code=code), self.assertRaises(languages.UnknownLanguage):
                languages.get(code)


    def test_every_pack_keeps_the_contract(self):
        codes = [pack.name for pack in pkgutil.iter_modules(languages.__path__) if pack.ispkg]
        self.assertEqual(codes, ["en", "ru"])
        for code in codes:
            with self.subTest(language=code):
                language = languages.get(code)
                self.assertEqual(language.code, code)
                self.assertEqual(set(language.default_pseudonyms), set(languages.PSEUDONYM_KEYS))
                self.assertTrue(all(language.default_pseudonyms.values()))
                # What words are compared by is itself in the compared form.
                for letter in language.same_letters.values():
                    self.assertEqual(key(letter, language), letter)
                for filler in language.fillers:
                    self.assertEqual(lexicon.filler(filler, language), filler)
                self.assertTrue(all(path.is_file() for path in language.vocabularies))
                names = [detector.name for detector in language.detectors]
                self.assertEqual(len(names), len(set(names)))
                for model in models.of(language):
                    self.assertIsInstance(model, models.Model)


class FileNameTests(unittest.TestCase):
    def test_file_names_are_english_whatever_the_language(self):
        # The two recordings of an interrupted interview give one name.
        for recording in ("НКО-ИП-07-Татьяна.m4a", "НКО-ИП-07-Татьяна2.m4a"):
            with self.subTest(recording=recording):
                self.assertEqual(
                    file_names.anonymized_text(recording), "НКО-ИП-07-Татьяна-transcript-anonymized.txt"
                )
                self.assertEqual(file_names.key(recording), "KEY-НКО-ИП-07-Татьяна-keep-separately.txt")
        self.assertEqual(file_names.anonymized_text(""), "interview-transcript-anonymized.txt")


class QuarantineTests(unittest.TestCase):
    """Outside the packs and the interface catalogs no string holds a
    letter of a particular language."""

    def test_python_strings_outside_the_packs_are_ascii(self):
        found = set()
        for path in sorted(PACKAGE_DIR.rglob("*.py")):
            name = path.relative_to(PACKAGE_DIR).as_posix()
            if name.startswith(("languages/", "locales/")):
                continue
            if _strings_with_foreign_letters(path.read_text(encoding="utf-8")):
                found.add(name)
        self.assertEqual(found - STILL_TO_CLEAN, set(), "text of a language outside the packs")
        self.assertEqual(STILL_TO_CLEAN - found, set(), "clean now: take it out of the list")

    def test_the_page_s_script_is_ascii(self):
        page = (RESOURCES / "app.html").read_text(encoding="utf-8")
        script = "\n".join(re.findall(r"<script>(.*?)</script>", page, flags=re.S))
        # Comments may quote what they like.
        script = re.sub(r"/\*.*?\*/", lambda found: "\n" * found.group().count("\n"), script, flags=re.S)
        lines = [line for line in script.splitlines() if _foreign(re.sub(r"(^|\s)//.*", "", line))]
        self.assertEqual(len(lines), PAGE_LINES_STILL_TO_CLEAN, "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
