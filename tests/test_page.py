"""The page as a folder of files: what the server gives out of it, and that
its modules name each other correctly.

A module that imports a name another does not export stops the whole page
from loading, and nothing on the Python side would notice."""

import inspect
import re
import unittest

from alumenans import operations, server  # noqa: F401  (operations: declares them)
from alumenans.anonymization import ALL_CATEGORIES, CATEGORIES
from alumenans.i18n import screen_sources
from alumenans.paths import PAGE
from alumenans.session import OPERATIONS

SOURCES = screen_sources()
MODULES = {name: text for name, text in SOURCES.items() if name.endswith(".js") and name != "i18n.js"}

IMPORT = re.compile(r'^import (?:\{(.*?)\} from )?"\./([\w.]+)";$', re.S | re.M)
EXPORT = re.compile(r"^export (?:async function|function|const|let) ([\w$]+)", re.M)


class ServedFilesTests(unittest.TestCase):
    def test_scripts_and_the_style_sheet_are_served(self):
        for name in ("main.js", "i18n.js", "style.css"):
            self.assertEqual(server.page_file(f"/page/{name}"), PAGE / name)

    def test_nothing_else_is(self):
        for path in (
            "/page/index.html",
            "/page/absent.js",
            "/page/../server.py",
            "/page/../page/main.js",
            "/page//main.js",
            "/main.js",
            "/page/",
        ):
            with self.subTest(path=path):
                self.assertIsNone(server.page_file(path))


class ModuleTests(unittest.TestCase):
    def test_the_markup_loads_the_catalog_then_the_modules(self):
        scripts = re.findall(r"<script[^>]*>", SOURCES["index.html"])
        self.assertEqual(
            scripts, ['<script src="/page/i18n.js">', '<script type="module" src="/page/main.js">']
        )

    def test_every_import_names_something_exported(self):
        exported = {name: set(EXPORT.findall(text)) for name, text in MODULES.items()}
        for name, text in MODULES.items():
            # Every line that starts with "import" is one this test understands.
            self.assertEqual(len(IMPORT.findall(text)), len(re.findall(r"^import\b", text, re.M)), name)
            for names, source in IMPORT.findall(text):
                with self.subTest(module=name, source=source):
                    self.assertIn(source, MODULES)
                    wanted = {item.strip() for item in names.split(",") if item.strip()}
                    self.assertEqual(wanted - exported[source], set())

    def test_every_module_is_reached_from_main(self):
        reached, waiting = set(), ["main.js"]
        while waiting:
            name = waiting.pop()
            if name not in reached:
                reached.add(name)
                waiting.extend(source for _names, source in IMPORT.findall(MODULES[name]))
        self.assertEqual(reached, set(MODULES))

    def test_only_main_runs_code_when_loaded(self):
        # Modules import each other in circles, which is safe while loading one
        # only declares things: nothing is used before the module it is in ran.
        declaration = re.compile(r"^(import|export|async function|function|const|let)\b")
        for name, text in MODULES.items():
            if name == "main.js":
                continue
            code = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
            lines = [
                line for line in code.splitlines()
                if line and not line[0].isspace() and line[0] not in "})]/" and not declaration.match(line)
            ]
            self.assertEqual(lines, [], name)


def arguments_at(text: str, start: int) -> int:
    """How many arguments the call whose opening bracket is at `start` has."""

    depth, count, anything, index = 0, 0, False, start
    while True:
        character = text[index]
        if character in "\"'`":
            # A string: skipped whole. (No call in the page has "${" in one.)
            index = text.index(character, index + 1)
            anything = True
        elif character in "([{":
            depth += 1
            anything = anything or depth > 1
        elif character in ")]}":
            depth -= 1
            if depth == 0:
                return count + anything
        elif character == "," and depth == 1:
            count += 1
        elif not character.isspace():
            anything = True
        index += 1


class ContractTests(unittest.TestCase):
    """The page asks for an operation as `app.<name>(...)`. Nothing compiles
    the page, so this is what notices a call to an operation that is not
    there, or with arguments it does not take."""

    CALLS = [
        (name, found.group(1), arguments_at(code, found.end() - 1))
        for name, text in MODULES.items()
        # Comments aside: they may say `app.<name>(` and need not mean it.
        for code in [re.sub(r"/\*.*?\*/", "", text, flags=re.S)]
        for found in re.finditer(r"\bapp\.(\w+)\(", code)
    ]

    def test_counting_arguments(self):
        for call, count in (
            ("f()", 0), ("f( )", 0), ("f(a)", 1), ("f(a, b)", 2), ("f(g(a, b), [c, d], {e, f})", 3),
            ('f("a, b", `c, d`)', 2), ("f(\n  a,\n  b\n)", 2), ("f(a ? b : c, d).then(g(1, 2, 3))", 2),
        ):
            with self.subTest(call=call):
                self.assertEqual(arguments_at(call, 1), count)

    def test_every_call_is_to_an_operation_with_arguments_it_takes(self):
        self.assertGreater(len(self.CALLS), 40)
        for module, name, count in self.CALLS:
            with self.subTest(module=module, call=name):
                self.assertIn(name, OPERATIONS)
                takes = OPERATIONS[name].arguments
                needed = sum(default is inspect.Parameter.empty for _name, _type, default in takes)
                self.assertTrue(needed <= count <= len(takes), f"{count} arguments, takes {needed} to {len(takes)}")

    def test_the_page_has_the_categories_of_the_application(self):
        listed = re.search(r"^export const CATEGORIES = \[(.*?)^\];", MODULES["groups.js"], re.S | re.M).group(1)
        keys = re.findall(r'\{key:"([\w:]+)"', listed)
        self.assertEqual(sorted(keys), sorted(ALL_CATEGORIES))
        # The anonymization key shows the categories in the application's order.
        self.assertEqual([key for key in keys if ":" not in key], list(CATEGORIES))

    def test_every_operation_is_asked_for(self):
        # An operation the page never calls is code nobody runs.
        self.assertEqual(set(OPERATIONS) - {name for _module, name, _count in self.CALLS}, set())

    def test_the_page_reaches_the_application_only_through_its_client(self):
        for name, text in MODULES.items():
            if name != "client.js":
                self.assertNotIn("pywebview.api", text.replace("window.pywebview.api.progress ===", ""), name)


if __name__ == "__main__":
    unittest.main()
