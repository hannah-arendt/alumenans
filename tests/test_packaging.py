#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The build must not lose files or dependencies.

The installer used to list modules one by one, and a new module was easy
to forget: everything worked in the developer's folder, but the installed
program crashed at startup. Now the installer and the Mac build take the
`alumenans` package whole, and what needs checking is different:

* that they really take the whole package, not individual files;
* that every third-party module the package imports is declared in
  pyproject.toml — otherwise it won't be in the build;
* that there is one version for all.
"""

import re
import tomllib
import unittest

from alumenans import __version__, languages, models
from alumenans.self_test import required_modules, third_party_imports
from alumenans.paths import PACKAGE_DIR, RESOURCES

REPO = PACKAGE_DIR.parents[1]
INSTALLER = REPO / "packaging" / "windows" / "ALumenans.iss"
PYPROJECT = REPO / "pyproject.toml"

# Module name in import → package name in pyproject.toml, where they differ.
DISTRIBUTION = {
    "webview": "pywebview",
    "onnx_asr": "onnx-asr",
    "huggingface_hub": "huggingface-hub",
    "sherpa_onnx": "sherpa-onnx",
    "imageio_ffmpeg": "imageio-ffmpeg",
    "objc": "pyobjc-core",
    "WebKit": "pyobjc-framework-WebKit",
}


def declared_dependencies() -> set[str]:
    with PYPROJECT.open("rb") as file:
        project = tomllib.load(file)["project"]
    return {
        re.split(r"[\[=<>;! ]", requirement, maxsplit=1)[0].lower()
        for requirement in project["dependencies"]
    }


class DependencyTests(unittest.TestCase):
    def test_every_third_party_import_is_declared(self):
        declared = declared_dependencies()
        for module, where in sorted(third_party_imports().items()):
            export = DISTRIBUTION.get(module, module).lower()
            with self.subTest(module=module):
                self.assertIn(
                    export,
                    declared,
                    f"{module} is imported in {sorted(where)}, "
                    "but not declared in pyproject.toml",
                )

    def test_what_the_builds_check_is_what_they_install(self):
        # A module that is checked but not installed would fail every build.
        declared = declared_dependencies()
        for module in required_modules("darwin"):
            export = DISTRIBUTION.get(module, module).lower()
            with self.subTest(module=module):
                self.assertIn(export, declared)

    def test_every_dependency_is_pinned_exactly(self):
        # The program ships to people together with these packages; only
        # the exact combination has been tested.
        with PYPROJECT.open("rb") as file:
            requirements = tomllib.load(file)["project"]["dependencies"]
        for requirement in requirements:
            with self.subTest(requirement=requirement):
                self.assertRegex(requirement.split(";")[0], r"==\d")


class InstallerContentsTests(unittest.TestCase):
    def setUp(self):
        if not INSTALLER.is_file():
            self.skipTest("the installer script is not available")
        self.script = INSTALLER.read_text(encoding="utf-8-sig")

    def test_the_whole_package_is_shipped(self):
        line = re.search(
            r'^Source: "\.\.\\\.\.\\src\\alumenans\\\*";[^\n]*$',
            self.script,
            re.M,
        )
        self.assertIsNotNone(line, "the installer does not take src\\alumenans as a whole")
        self.assertIn('DestDir: "{app}\\alumenans"', line.group(0))
        self.assertIn("recursesubdirs", line.group(0))
        self.assertIn("__pycache__", line.group(0))

    def test_no_module_is_listed_one_by_one(self):
        # A per-file list is exactly what someone once forgot to update.
        self.assertNotRegex(self.script, r'Source: "[^"]*\.py"')

    def test_the_program_starts_as_a_module(self):
        for section in ("[Icons]", "[Run]"):
            with self.subTest(section=section):
                relative = self.script.split(section, 1)[1].split("\n[", 1)[0]
                self.assertIn('Parameters: "-m alumenans"', relative)
                self.assertIn('WorkingDir: "{app}"', relative)

    def test_the_installer_speaks_both_interface_languages(self):
        languages = self.script.split("[Languages]", 1)[1].split("\n[", 1)[0]
        for name in ("russian", "english"):
            with self.subTest(language=name):
                self.assertIn(f'Name: "{name}";', languages)
        # The installer's language seeds the program's, without overriding a later choice.
        self.assertIn("\\.ui-language", self.script)
        self.assertIn("if not FileExists(LanguageFile)", self.script)

    def test_an_upgrade_replaces_the_code_whole(self):
        # The installer never removes a file the new version no longer has:
        # a dropped package or a removed module would stay after an upgrade.
        delete = self.script.split("[InstallDelete]")[1].split("\n[")[0]
        for folder in ("runtime", "alumenans", "licenses"):
            self.assertIn(f'Type: filesandordirs; Name: "{{app}}\\{folder}"', delete)

    def test_the_models_of_an_earlier_version_get_the_names_of_today(self):
        # The installer moves the models that an earlier version kept in
        # {app} to the data folder. If a model is renamed later, the
        # installer would move it to a folder that the app does not look in.
        adopted = re.findall(r"^    AdoptModel\('\w+', '([^']+)'\);$", self.script, re.M)
        self.assertEqual(len(adopted), 3)
        known = {model.name for code in languages.codes() for model in models.of(languages.get(code))}
        self.assertLessEqual(set(adopted), known)

    def test_the_version_is_the_same_everywhere(self):
        version = re.search(r'#define AppVersion "([^"]+)"', self.script).group(1)
        with PYPROJECT.open("rb") as file:
            self.assertEqual(tomllib.load(file)["project"]["version"], version)
        with (REPO / "uv.lock").open("rb") as file:
            packages = tomllib.load(file)["package"]
        self.assertEqual([p["version"] for p in packages if p["name"] == "alumenans"], [version])
        self.assertEqual(__version__, version)


class ResourceTests(unittest.TestCase):
    def test_interface_and_dictionary_live_in_the_package(self):
        for path in (
            RESOURCES / "page" / "index.html",
            RESOURCES / "page" / "main.js",
            RESOURCES / "ALumenans_logo.ico",
            RESOURCES / "ALumenans_logo.png",
            PACKAGE_DIR / "languages" / "ru" / "ru-ngo.txt",
        ):
            with self.subTest(path=path.name):
                self.assertTrue(path.is_file())

    def test_there_is_only_one_dictionary(self):
        # Two lists of the same thing raise the question "which one do I
        # edit", which gets decided anew every time.
        self.assertEqual(list(PACKAGE_DIR.rglob("proofreading_lexicon.json")), [])


if __name__ == "__main__":
    unittest.main()
