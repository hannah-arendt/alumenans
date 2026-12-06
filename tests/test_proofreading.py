#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sys
import unittest

from alumenans.document.editing import retext
from alumenans.detection.curated import curated_entries
from alumenans.document.interview import Dismissal
from alumenans.document.transcript import from_machine_turns, validate
from alumenans.paths import PACKAGE_DIR
from alumenans.proofreading import (
    analyze_proofreading,
    check,
)


class SuggestionTests(unittest.TestCase):
    def test_curated_people_and_organizations_are_loaded(self):
        references = curated_entries()
        by_canonical = {
            item["canonical"]: item
            for item in references
        }

        self.assertIn("Аббас Галлямов", by_canonical)
        self.assertIn("Роскомсвобода", by_canonical)
        self.assertEqual(by_canonical["Аббас Галлямов"]["kind"], "person")
        self.assertEqual(
            by_canonical["Роскомсвобода"]["kind"],
            "organization",
        )

    def test_unknown_word_gets_a_plausible_spelling_suggestion(self):
        result = analyze_proofreading(
            [
                {
                    "start": 0,
                    "end": 4,
                    "speaker": 1,
                    "text": "Это мжно исправить.",
                }
            ]
        )

        issue = next(item for item in result["issues"] if item["text"] == "мжно")
        self.assertEqual(issue["suggestion"], "можно")

    def test_interview_guide_headings_do_not_become_name_suggestions(self):
        result = analyze_proofreading(
            [
                {
                    "start": 0,
                    "end": 10,
                    "speaker": 1,
                    "text": "Наверное, это можно сделать. Можно продолжить.",
                }
            ],
            (
                "О себе (2-3 мин)\n"
                "1. Расскажите немного о себе, если вам комфортно.\n"
                "Возможно\n"
                "Завершение"
            ),
        )

        term_issues = [
            issue for issue in result["issues"] if issue["kind"] == "term"
        ]
        self.assertEqual(term_issues, [])
        self.assertNotIn("Возможно", result["notes_terms"])
        self.assertNotIn("Завершение", result["notes_terms"])


    def test_low_acoustic_confidence_becomes_a_review_marker(self):
        result = analyze_proofreading(
            [
                {
                    "start": 0,
                    "end": 10,
                    "speaker": 1,
                    "text": "Это транстрибирование.",
                    "words": [
                        {
                            "start": 0,
                            "end": 1,
                            "text": "Это",
                            "confidence": 0.99,
                        },
                        {
                            "start": 1,
                            "end": 3,
                            "text": "транстрибирование.",
                            "confidence": 0.54,
                        },
                    ],
                }
            ]
        )

        hearing = next(issue for issue in result["issues"] if issue["kind"] == "hearing")
        self.assertEqual(hearing["text"], "транстрибирование")

    def test_moderately_uncertain_normal_word_is_not_highlighted(self):
        result = analyze_proofreading(
            [
                {
                    "start": 0,
                    "end": 3,
                    "speaker": 1,
                    "text": "Можно продолжить.",
                    "words": [
                        {
                            "start": 0,
                            "end": 1,
                            "text": "Можно",
                            "confidence": 0.61,
                        }
                    ],
                }
            ]
        )

        self.assertFalse(
            any(
                issue["kind"] == "hearing" and issue["text"] == "Можно"
                for issue in result["issues"]
            )
        )

    def test_very_uncertain_normal_word_is_still_highlighted(self):
        result = analyze_proofreading(
            [
                {
                    "start": 0,
                    "end": 3,
                    "speaker": 1,
                    "text": "Можно продолжить.",
                    "words": [
                        {
                            "start": 0,
                            "end": 1,
                            "text": "Можно",
                            "confidence": 0.31,
                        }
                    ],
                }
            ]
        )

        self.assertTrue(
            any(
                issue["kind"] == "hearing" and issue["text"] == "Можно"
                for issue in result["issues"]
            )
        )

    def test_full_text_is_checked_without_a_global_issue_limit(self):
        turns = [
            {
                "start": index,
                "end": index + 1,
                "speaker": 1,
                "text": f"Ошибка абракадабризм{index}.",
            }
            for index in range(125)
        ]

        result = analyze_proofreading(turns)

        self.assertGreater(len(result["issues"]), 120)
        self.assertTrue(
            any(issue["turn_index"] == 124 for issue in result["issues"])
        )


def machine_turn(speaker, words, start=0.0):
    """Words are texts, or (text, confidence) pairs; one word per second."""

    entries = []
    for index, word in enumerate(words):
        text, confidence = word if isinstance(word, tuple) else (word, 0.95)
        entries.append(
            {"text": text, "start": start + index, "end": start + index + 0.8, "confidence": confidence}
        )
    return {"speaker": speaker, "words": entries}


class CheckTests(unittest.TestCase):
    def transcript(self):
        return from_machine_turns(
            [
                machine_turn(1, ["Где", "вы", "были?"]),
                machine_turn(2, ["Я", "ходила", "в", ("магазин,", 0.2), "потом", "домой."], start=10.0),
            ]
        )

    def test_a_flag_is_on_the_whole_word(self):
        transcript = self.transcript()
        flags = check(transcript)["flags"]
        self.assertEqual([flag["kind"] for flag in flags], ["hearing"])
        flag = flags[0]
        self.assertEqual(flag["span"], [7, 7])
        self.assertEqual(transcript.word(7).text, "магазин,")
        self.assertEqual(set(flag), {"id", "kind", "span", "text", "message", "suggestion"})
        self.assertEqual(flag["text"], "магазин")

    def test_a_flag_is_recognised_again_until_its_words_change(self):
        transcript = self.transcript()
        first = check(transcript)["flags"][0]["id"]
        elsewhere, _ = retext(transcript, 1, "А где вы были вчера?")
        nearby, _ = retext(transcript, 2, "Я потом ходила в магазин, потом домой.")
        self.assertEqual(check(elsewhere)["flags"][0]["id"], first)
        self.assertEqual(check(nearby)["flags"][0]["id"], first)

    def test_a_dismissed_flag_is_left_out(self):
        transcript = self.transcript()
        self.assertEqual(check(transcript, dismissals=[Dismissal((7, 7), "repeat")])["flags"][0]["id"], "hearing-7-7")
        self.assertEqual(check(transcript, dismissals=[Dismissal((7, 7), "hearing")])["flags"], [])

    def test_a_flag_follows_its_word_when_the_turn_is_edited(self):
        edited, _ = retext(self.transcript(), 2, "Я потом ходила в магазин, потом домой.")
        self.assertEqual(check(edited)["flags"][0]["span"], [7, 7])

    def test_a_retyped_word_is_no_longer_doubted(self):
        edited, _ = retext(self.transcript(), 2, "Я ходила в магазинчик, потом домой.")
        self.assertEqual(check(edited)["flags"], [])

    def test_the_checks_read_what_a_person_typed_as_it_is(self):
        # Cleanup would change this text. The checks must not, or their
        # character positions would be those of another text.
        typed, _ = retext(self.transcript(), 1, "Ну ,  где вы были??")
        found = analyze_proofreading(
            [{"speaker": turn.speaker, "start": turn.start, "end": turn.end, "text": turn.text}
             for turn in typed.turns]
        )
        self.assertEqual([turn["text"] for turn in found["turns"]], [turn.text for turn in typed.turns])


class CorpusTests(unittest.TestCase):
    """On the recordings of the test corpus, when there are any."""

    def test_every_finding_of_the_checks_becomes_a_flag_on_its_words(self):
        sys.path.insert(0, str(PACKAGE_DIR.parents[1] / "tools"))
        import corpus

        cases = [case for case in corpus.discover() if case.transcript_path.is_file()]
        if not cases:
            self.skipTest("no transcribed recordings in tests/corpus")
        for case in cases:
            with self.subTest(case=case.name):
                transcript = from_machine_turns(corpus.load_transcript(case)["turns"])
                validate(transcript)
                found = analyze_proofreading(
                    [
                        {"speaker": turn.speaker, "start": turn.start, "end": turn.end,
                         "text": turn.text,
                         "words": [{"text": word.text, "confidence": word.confidence}
                                   for word in turn.words]}
                        for turn in transcript.turns
                    ]
                )
                flags = check(transcript)["flags"]
                self.assertEqual(len(flags), len(found["issues"]))
                self.assertTrue(flags)
                for flag, issue in zip(flags, found["issues"]):
                    turn = transcript.turns[transcript.positions[flag["span"][0]][0]]
                    low, high = (transcript.positions[word_id][1] for word_id in flag["span"])
                    words = turn.words[low : high + 1]
                    text = " ".join(word.text for word in words)
                    self.assertIn(issue["text"], text)
                    if issue["kind"] == "hearing":
                        self.assertEqual(len(words), 1)


if __name__ == "__main__":
    unittest.main()
