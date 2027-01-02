"""End-to-end checks on real recordings, and tests of the harness that runs them.

The recordings live in tests/corpus (see the README there). A machine that
has none of them, such as CI today, skips the end-to-end part.
"""

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
from pathlib import Path

import numpy as np

from alumenans import languages
from alumenans.document.speech_table import SpeechTable
from alumenans.paths import PACKAGE_DIR

REPO = PACKAGE_DIR.parents[1]

_spec = importlib.util.spec_from_file_location("corpus_tool", REPO / "tools" / "corpus.py")
corpus = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = corpus
_spec.loader.exec_module(corpus)


def make_case(root: Path, name: str = "sample", **manifest) -> "corpus.Case":
    folder = root / name
    folder.mkdir(parents=True)
    lines = [f"{key} = {json.dumps(value)}" for key, value in manifest.items()]
    (folder / corpus.MANIFEST).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return corpus.load_case(folder)


def give_transcript(case, turns) -> None:
    """Puts an accepted transcript into the case, as `transcribe` and
    `accept` would."""

    case.accepted("transcript").parent.mkdir(parents=True, exist_ok=True)
    case.accepted("transcript").write_text(json.dumps({"turns": turns}), encoding="utf-8")


TURNS = [
    {"speaker": 1, "start": 0.0, "end": 4.0, "text": "Расскажите, пожалуйста, о себе."},
    {"speaker": 2, "start": 4.0, "end": 9.0, "text": "Меня зовут Мария."},
    {"speaker": 2, "start": 9.0, "end": 14.0, "text": "Я живу в Казани."},
]


def heard(speaker: int, start: float, words: list[tuple[str, float]]) -> dict:
    """A turn as transcription returns it: each word with the speech
    model's confidence."""

    return {
        "speaker": speaker,
        "start": start,
        "end": start + len(words),
        "text": " ".join(text for text, _ in words),
        "words": [
            {"text": text, "start": start + index, "end": start + index + 0.5, "confidence": confidence}
            for index, (text, confidence) in enumerate(words)
        ],
    }


HEARD = [
    heard(1, 0.0, [("Расскажите", 0.99), ("о", 0.99), ("себе.", 0.99)]),
    heard(2, 4.0, [("Я", 0.99), ("живу", 0.99), ("в", 0.99), ("Кзани.", 0.3)]),
]


class TemporaryCorpus(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)


class DiscoveryTests(TemporaryCorpus):
    def test_a_folder_with_a_manifest_is_a_case(self):
        make_case(self.root, "one", audio="a.m4a", speakers=3)
        (self.root / "not-a-case").mkdir()
        cases = corpus.discover([self.root, self.root / "absent"])
        self.assertEqual([case.folder.name for case in cases], ["one"])
        self.assertEqual(cases[0].speakers, 3)
        self.assertEqual(cases[0].audio, self.root / "one" / "a.m4a")

    def test_the_private_part_of_the_corpus_is_not_committed(self):
        ignored = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("tests/corpus/private/", ignored)

    def test_a_change_to_a_private_case_ends_with_the_command_that_pushes_it(self):
        private = make_case(self.root / "private", "one")
        public = make_case(self.root / "public", "two")
        with redirect_stdout(io.StringIO()) as said:
            corpus.remind_to_push([public])
        self.assertEqual(said.getvalue(), "")
        with redirect_stdout(io.StringIO()) as said:
            corpus.remind_to_push([public, private])
        self.assertTrue(said.getvalue().endswith("run: make corpus-push\n"))


class OutputTests(TemporaryCorpus):
    def test_a_stage_without_an_accepted_transcript_is_skipped(self):
        case = make_case(self.root, audio="a.m4a")
        with self.assertRaises(corpus.StageUnavailable):
            corpus.run_stage(case, "proofreading")

    def test_canonical_text_does_not_depend_on_key_order_or_float_noise(self):
        first = corpus.canonical({"b": 0.1 + 0.2, "a": [1, {"y": 1, "x": 2}]})
        second = corpus.canonical({"a": [1, {"x": 2, "y": 1}], "b": 0.3})
        self.assertEqual(first, second)
        self.assertIn("Мария", corpus.canonical({"name": "Мария"}))

    def test_an_output_waits_until_it_is_accepted(self):
        case = make_case(self.root)
        first = corpus.canonical({"issues": [1, 2]})
        self.assertEqual(corpus.settle(case, "proofreading", first), "Nothing is accepted yet.")
        self.assertEqual(case.waiting("proofreading").read_text(encoding="utf-8"), first)
        self.assertEqual(corpus.accept(case), ["proofreading"])
        self.assertFalse(case.waiting("proofreading").exists())
        self.assertEqual(corpus.accept(case), [])

        self.assertIsNone(corpus.settle(case, "proofreading", first))
        self.assertFalse(case.waiting("proofreading").exists())

        diff = corpus.settle(case, "proofreading", corpus.canonical({"issues": [1, 3]}))
        self.assertIn("-  2", diff)
        self.assertIn("+  3", diff)
        self.assertTrue(case.waiting("proofreading").exists())
        # The same output as the accepted one again: nothing waits any more.
        self.assertIsNone(corpus.settle(case, "proofreading", first))
        self.assertFalse(case.waiting("proofreading").exists())

    def test_two_transcripts_are_compared_by_their_turns(self):
        changed = [dict(turn) for turn in TURNS]
        changed[2]["text"] = "Я живу в Рязани."
        diff = corpus.difference(
            "transcript", json.dumps({"turns": TURNS}), json.dumps({"turns": changed})
        )
        self.assertIn("-[00:09.0] 2: Я живу в Казани.", diff)
        self.assertIn("+[00:09.0] 2: Я живу в Рязани.", diff)
        same = corpus.difference(
            "transcript", json.dumps({"turns": TURNS}), json.dumps({"turns": TURNS, "duration": 1})
        )
        self.assertNotIn("@@", same)

    def test_the_proofreading_stage_gives_the_flags_of_the_check(self):
        case = make_case(self.root, audio="a.m4a")
        give_transcript(case, HEARD)
        (flag,) = json.loads(corpus.run_stage(case, "proofreading"))["flags"]
        self.assertEqual(flag["text"], "Кзани")

    def test_the_table_of_the_speech_model_goes_with_its_transcript(self):
        # The table of the recording of HEARD. At the last word, which
        # begins after 7 seconds, the model gave another wording half the
        # probability of the one that it wrote.
        rows = np.full((200, 3), -20.0, dtype=np.float32)
        rows[:, 0] = 0.0
        rows[7 * 25] = np.log([0.1, 0.6, 0.3])
        table = SpeechTable.of(
            [rows], model="a-speech-model", pieces=("<blk>", " Кзани", " Казани"), blank=0, frame_seconds=0.04
        )
        about = {key: value for key, value in table.as_json().items() if key != "content"}
        transcript = json.dumps({"turns": HEARD, "table": about})
        case = make_case(self.root, audio="a.m4a")

        # As `transcribe` leaves them in out/.
        case.waiting("transcript").parent.mkdir(parents=True)
        case.table(case.waiting).write_bytes(table.content())
        self.assertEqual(corpus.settle(case, "transcript", transcript), "Nothing is accepted yet.")
        self.assertEqual(corpus.accept(case), ["transcript"])
        self.assertFalse(case.table(case.waiting).exists())
        self.assertEqual(corpus.accepted_table(case).frames(0, 200), table.frames(0, 200))

        # The suggestions of a flag are read from the table.
        (flag,) = json.loads(corpus.run_stage(case, "proofreading"))["flags"]
        self.assertEqual((flag["text"], flag["suggestions"]), ("Кзани", ["Казани"]))

        # The same transcript again: nothing waits, and no table either.
        case.table(case.waiting).write_bytes(table.content())
        self.assertIsNone(corpus.settle(case, "transcript", transcript))
        self.assertFalse(case.table(case.waiting).exists())

    def test_flags_are_measured_against_the_reference(self):
        case = make_case(self.root, audio="a.m4a")
        give_transcript(case, HEARD)
        flags = corpus.run_stage(case, "proofreading")
        self.assertEqual(corpus.numbers(case, "proofreading", flags), {})
        case.reference_path.write_text(
            "[00:00] Собеседник 1: Расскажите о себе.\n"
            "[00:04] Собеседник 2: Я живу в Казани.\n"
            "[00:09]\n",
            encoding="utf-8",
        )
        self.assertEqual(
            corpus.numbers(case, "proofreading", flags),
            {"flag_precision": 1.0, "flag_recall": 1.0},
        )
        reference, _ = corpus.read_reference(case)
        counts = corpus.flag_counts(
            corpus.accepted_transcript(case), json.loads(flags)["flags"], reference, case.pack
        )
        self.assertEqual(
            {name: value for name, value in counts.items() if name != "confidence"},
            {
                "words": 7,
                "wrong_words": 1,
                "flags": 1,
                "flags_on_wrong_words": 1,
                "wrong_words_with_a_flag": 1,
            },
        )
        self.assertEqual(counts["confidence"][0], {"from": 0.0, "words": 1, "wrong": 1})
        self.assertEqual(counts["confidence"][-1], {"from": 0.95, "words": 6, "wrong": 0})

    def test_the_detection_stage_reads_the_reference(self):
        case = make_case(self.root, audio="a.m4a")
        with self.assertRaises(corpus.StageUnavailable):
            corpus.run_stage(case, "detection")
        case.reference_path.write_text(REFERENCE, encoding="utf-8")
        with patch.object(corpus, "detect", return_value={"findings": []}) as detect:
            corpus.run_stage(case, "detection")
        (_, turns), _ = detect.call_args
        self.assertEqual(
            turns[1]["text"], "Меня зовут Мария. Я живу в Казани, как и Толстой когда-то."
        )


REFERENCE = """\
[00:00] Собеседник 1: Расскажите, пожалуйста, о себе.
[00:04] Собеседник 2: Меня зовут {{Мария|person}}. Я живу в {{Казани|place}},
как и {{Толстой|person}} когда-то.
[00:14]
"""


GROUPED = """\
[00:00] Собеседник 1: Расскажите, пожалуйста, о себе.
[00:04] Собеседник 2: {{Мария|person#1}}. Мама тоже у {{Марии|person#1}}, в {{Казани|place}}.
[00:09] Собеседник 1: А другая {{Мария|person#4}}?
[00:14]
"""


class ReferenceTests(TemporaryCorpus):
    def test_marks_are_removed_and_located(self):
        clean, marks = corpus.strip_markup("Меня зовут {{Мария|person}}, я из {{Казани|place:city}}.")
        self.assertEqual(clean, "Меня зовут Мария, я из Казани.")
        self.assertEqual([mark["cat"] for mark in marks], ["person", "place"])
        self.assertEqual([mark["kind"] for mark in marks], [None, "city"])
        self.assertEqual([mark["entity"] for mark in marks], [None, None])
        for mark in marks:
            self.assertEqual(clean[mark["start"]:mark["stop"]], mark["text"])
        # The label follows the last bar: the fragment may hold bars and colons.
        _, (mark,) = corpus.strip_markup("{{https://example.com/a|b:c|contact#7}}")
        self.assertEqual(
            (mark["text"], mark["cat"], mark["entity"]), ("https://example.com/a|b:c", "contact", 7)
        )

    def test_the_reference_is_read_without_its_marks(self):
        reference, marks = corpus.parse_marked_reference(REFERENCE, languages.get("ru"))
        self.assertEqual(len(reference.turns), 2)
        self.assertEqual(reference.end, 14.0)
        self.assertEqual(
            reference.turns[1].text,
            "Меня зовут Мария. Я живу в Казани, как и Толстой когда-то.",
        )
        self.assertEqual(marks[0], [])
        self.assertEqual([mark["text"] for mark in marks[1]], ["Мария", "Казани", "Толстой"])

    def test_a_draft_reference_is_the_transcript_in_the_reference_format(self):
        case = make_case(self.root, audio="a.m4a")
        give_transcript(case, TURNS)
        draft = corpus.draft_reference(case, mark=False)
        self.assertEqual(
            draft.splitlines()[1], "[00:04.0] Собеседник 2: Меня зовут Мария."
        )
        reference, marks = corpus.parse_marked_reference(draft, case.pack)
        self.assertEqual([turn.text for turn in reference.turns], [t["text"] for t in TURNS])
        self.assertEqual(reference.end, 14.1)
        case.reference_path.write_text(draft, encoding="utf-8")
        self.assertEqual(corpus.case_metrics(case)["wer"], 0.0)

    def test_an_interview_corrected_in_the_app_becomes_a_reference(self):
        from alumenans.document.interview import Interview, Visible, mark, set_decision
        from alumenans.document.transcript import from_machine_turns
        from alumenans.storage.cipher import StudySecret
        from alumenans.storage.interview_store import Details, InterviewStore
        from alumenans.study.study import interview_path_for

        case = make_case(self.root, audio="a.m4a")
        machine = from_machine_turns(
            [
                {
                    "speaker": turn["speaker"],
                    "words": [
                        {"text": word, "start": turn["start"] + index, "end": turn["start"] + index + 0.5}
                        for index, word in enumerate(turn["text"].split())
                    ],
                }
                for turn in TURNS
            ]
        )
        name, city = machine.turns[1].words[-1], machine.turns[2].words[-1]
        opened = Interview(transcript=machine)
        # One entity is masked and one is left visible: both are marks.
        corrected = mark(opened, (name.id, name.id), "person")
        corrected = mark(corrected, (city.id, city.id), "place:city")
        corrected = set_decision(corrected, 2, Visible())
        study = self.root / "study"
        study.mkdir()
        store = InterviewStore.create(
            interview_path_for(case.audio, study),
            StudySecret.create("a password"),
            machine,
            Details(14.0, "ru", "a"),
        )
        store.save(corrected, opened)
        store.close()

        reference = corpus.study_reference(case, study, "a password")
        self.assertEqual(
            reference.splitlines(),
            [
                "[00:00.0] Собеседник 1: Расскажите, пожалуйста, о себе.",
                "[00:04.0] Собеседник 2: Меня зовут {{Мария|person#1}}.",
                "[00:09.0] Собеседник 2: Я живу в {{Казани|place:city#2}}.",
                "[00:12.6]",
            ],
        )
        with self.assertRaises(corpus.CorpusError):
            corpus.study_reference(case, study, "another password")
        with self.assertRaises(corpus.CorpusError):
            corpus.study_reference(case, self.root / "empty", "a password")

    def test_recognition_is_measured_against_the_reference(self):
        case = make_case(self.root, audio="a.m4a")
        heard = [dict(turn) for turn in TURNS]
        heard[2]["text"] = "Я живу в Рязани."
        give_transcript(case, heard)
        case.reference_path.write_text(
            "[00:00] Собеседник 1: Расскажите, пожалуйста, о себе.\n"
            "[00:04] Собеседник 2: Меня зовут Мария. Я живу в Казани.\n"
            "[00:14]\n",
            encoding="utf-8",
        )
        numbers = corpus.case_metrics(case)
        self.assertEqual(numbers["wer"], round(1 / 11, 4))
        self.assertEqual((numbers["speaker_repairs"], numbers["speaker_wrong_words"]), (0, 0))
        self.assertNotIn("detection_recall", numbers)

    def test_a_case_without_a_reference_has_no_metrics(self):
        case = make_case(self.root, audio="a.m4a")
        give_transcript(case, TURNS)
        self.assertEqual(corpus.case_metrics(case), {})

    def test_findings_are_measured_against_the_marks(self):
        _, marks = corpus.parse_marked_reference(REFERENCE, languages.get("ru"))
        # The marks of the second turn: a name at 11-16, a city at 27-33, a name at 41-48.
        found = [
            {"turn": 1, "start": 11, "stop": 16, "cat": "person"},
            {"turn": 1, "start": 27, "stop": 33, "cat": "place:city"},
            {"turn": 0, "start": 0, "stop": 10, "cat": "person"},
            {"turn": 1, "start": 41, "stop": 48, "cat": "org"},
        ]
        self.assertEqual(
            corpus.detection_numbers(found, marks),
            {"detection_recall": 1.0, "detection_precision": 0.75, "category_accuracy": round(2 / 3, 4)},
        )
        self.assertEqual(corpus.detection_numbers(found, [[], []]), {})

    def test_the_marks_are_grouped_as_if_nothing_was_decided(self):
        case = make_case(self.root, audio="a.m4a", language="ru")
        case.reference_path.write_text(GROUPED, encoding="utf-8")
        groups = json.loads(corpus.run_stage(case, "grouping"))["groups"]
        self.assertEqual(
            [(group["cat"], [place["text"] for place in group["places"]]) for group in groups],
            [("person", ["Мария", "Марии", "Мария"]), ("place", ["Казани"])],
        )
        self.assertEqual(groups[0]["places"][1], {"turn": 1, "start": 19, "text": "Марии"})

    def test_groups_are_measured_in_pairs_of_marks(self):
        case = make_case(self.root, audio="a.m4a", language="ru")
        case.reference_path.write_text(GROUPED, encoding="utf-8")
        _, marks = corpus.read_reference(case)
        # The reference: the first two names are one person, the third another.
        self.assertEqual(
            [mark["entity"] for turn in marks for mark in turn], [1, 1, None, 4]
        )
        # The program put all three together: one pair of three is right.
        output = corpus.run_stage(case, "grouping")
        self.assertEqual(
            corpus.numbers(case, "grouping", output),
            {"grouping_precision": round(1 / 3, 4), "grouping_recall": 1.0},
        )
        apart = [
            {"cat": "person", "places": [{"turn": turn, "start": start}]}
            for turn, start in ((1, 0), (1, 19), (2, 9))
        ]
        self.assertEqual(corpus.grouping_numbers(apart, marks), {"grouping_recall": 0.0})
        _, unnumbered = corpus.parse_marked_reference(REFERENCE, languages.get("ru"))
        self.assertEqual(corpus.grouping_numbers(apart, unnumbered), {})

    def test_the_numbers_that_moved_are_shown_with_a_change(self):
        case = make_case(self.root, audio="a.m4a")
        give_transcript(case, TURNS)
        case.reference_path.write_text(
            "[00:00] Собеседник 1: Расскажите, пожалуйста, о себе.\n"
            "[00:04] Собеседник 2: Меня зовут Мария. Я живу в Казани.\n"
            "[00:14]\n",
            encoding="utf-8",
        )
        accepted = case.accepted("transcript").read_text(encoding="utf-8")
        self.assertEqual(corpus.moved(case, "transcript", accepted), [])
        heard = [dict(turn) for turn in TURNS]
        heard[2]["text"] = "Я живу в Рязани."
        self.assertEqual(
            corpus.moved(case, "transcript", json.dumps({"turns": heard})),
            [f"wer: 0.0 -> {round(1 / 11, 4)}"],
        )


# ---------------------------------------------------------------------------
# The corpus itself
# ---------------------------------------------------------------------------


class CorpusTests(unittest.TestCase):
    """Every case in tests/corpus: the output of each quick stage is the
    accepted one.

    A failure is not necessarily a bug: it says the output changed. Look at
    what `python tools/corpus.py run` prints, and if the change is
    intended, accept it with `python tools/corpus.py accept`."""

    @classmethod
    def setUpClass(cls):
        cls.cases = corpus.select([])

    def setUp(self):
        if not self.cases:
            self.skipTest("no cases in tests/corpus")

    def _check_stage(self, stage):
        for case in self.cases:
            with self.subTest(case=case.name):
                try:
                    diff = corpus.settle(case, stage, corpus.run_stage(case, stage))
                except corpus.StageUnavailable as reason:
                    self.skipTest(str(reason))
                if diff is not None and not case.accepted(stage).is_file():
                    self.fail(
                        f"Nothing is accepted for «{stage}» yet. The output is in "
                        f"{case.waiting(stage)}; if it is fine, accept it: "
                        f"python tools/corpus.py accept {case.folder.name}"
                    )
                if diff is not None:
                    self.fail(
                        f"«{stage}» output changed; full output in "
                        f"{case.waiting(stage)}\n{diff}"
                    )

    def test_proofreading(self):
        self._check_stage("proofreading")

    def test_detection(self):
        self._check_stage("detection")

    def test_grouping(self):
        self._check_stage("grouping")


if __name__ == "__main__":
    unittest.main()
