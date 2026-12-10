"""The recording languages: the packs, and the line between them and the
code that must work for any language."""

import ast
import re
import unittest

from alumenans import file_names, languages, lexicon, models
from alumenans.i18n import screen_sources
from alumenans.paths import PACKAGE_DIR
from alumenans.text import key

# The lines of the page's script that still hold text of a language: the
# similar forms of "replace everywhere".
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
        self.assertEqual(languages.codes(), ["en", "ru"])
        for code in languages.codes():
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
        for path in sorted(PACKAGE_DIR.rglob("*.py")):
            name = path.relative_to(PACKAGE_DIR).as_posix()
            if not name.startswith(("languages/", "locales/")):
                with self.subTest(file=name):
                    self.assertEqual(_strings_with_foreign_letters(path.read_text(encoding="utf-8")), [])

    def test_the_page_s_script_is_ascii(self):
        script = "\n".join(
            text for name, text in screen_sources().items() if name.endswith(".js") and name != "i18n.js"
        )
        # Comments may quote what they like.
        script = re.sub(r"/\*.*?\*/", lambda found: "\n" * found.group().count("\n"), script, flags=re.S)
        lines = [line for line in script.splitlines() if _foreign(re.sub(r"(^|\s)//.*", "", line))]
        self.assertEqual(len(lines), PAGE_LINES_STILL_TO_CLEAN, "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
