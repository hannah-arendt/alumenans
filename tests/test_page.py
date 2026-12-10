"""The page as a folder of files: what the server gives out of it, and that
its modules name each other correctly.

A module that imports a name another does not export stops the whole page
from loading, and nothing on the Python side would notice."""

import re
import unittest

from alumenans import server
from alumenans.i18n import screen_sources
from alumenans.paths import PAGE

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


if __name__ == "__main__":
    unittest.main()
