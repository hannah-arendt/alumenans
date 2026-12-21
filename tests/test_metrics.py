#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Testing the quality measure.

A metric deserves no more trust than any other code: if it is wrong itself,
the argument about whether things got better just moves one level up.
"""

import sys
import unittest

from alumenans import languages
from alumenans.paths import PACKAGE_DIR

sys.path.insert(0, str(PACKAGE_DIR.parents[1] / "tools"))

from metrics import (  # noqa: E402
    ReferenceTurn,
    align_words,
    alignment,
    best_mapping,
    detection_scores,
    flag_scores,
    grouping_scores,
    confidence_bands,
    evaluate,
    flag_quality,
    normalize_words,
    parse_reference,
    speaker_error_rate,
    word_error_rate,
    wrong_words,
)


TIMECODED = """[00:00] Спикер 1: Угу.
[00:03] Спикер 2: А тогда я ещё раз повторю, что наша цель
понять опыт людей.
[00:20] Спикер 1: Потому что я совершенно без понятия.
[00:30]"""


RU = languages.get("ru")


class ReferenceParsingTests(unittest.TestCase):
    def test_timecodes_and_wrapped_lines(self):
        reference = parse_reference(TIMECODED, RU)
        self.assertEqual(len(reference), 3)
        self.assertEqual(reference.end, 30.0)
        self.assertEqual([turn.start for turn in reference], [0.0, 3.0, 20.0])
        self.assertIn("понять опыт людей", reference[1].text)

    def test_hours_are_understood(self):
        reference = parse_reference("[01:02:03] Спикер 1: Да.\n[01:02:10]", RU)
        self.assertAlmostEqual(reference[0].start, 3723.0)

    def test_closing_timecode_is_required(self):
        with self.assertRaises(ValueError):
            parse_reference("[00:00] Спикер 1: Да.", RU)

    def test_closing_timecode_must_follow_the_last_turn(self):
        with self.assertRaises(ValueError):
            parse_reference("[00:30] Спикер 1: Да.\n[00:10]", RU)

    def test_turn_without_a_timecode_is_reported(self):
        with self.assertRaises(ValueError) as raised:
            parse_reference("[00:00] Спикер 1: Да.\nСпикер 2: Нет.\n[00:30]", RU)
        self.assertIn("without a timecode", str(raised.exception))

    def test_a_line_that_begins_with_another_word_and_a_number_is_not_a_turn(self):
        reference = parse_reference("[00:00] Спикер 1: Мы были\nв 5. Потом ушли.\nГлава 2: начало.\n[00:30]", RU)
        self.assertEqual([turn.text for turn in reference], ["Мы были в 5. Потом ушли. Глава 2: начало."])



class WordErrorTests(unittest.TestCase):
    def test_case_yo_and_punctuation_are_ignored(self):
        self.assertEqual(
            normalize_words("Ещё, «Мария»! Всё.", RU),
            ["еще", "мария", "все"],
        )

    def test_error_kinds_are_counted_separately(self):
        counts = align_words(
            ["один", "два", "три", "четыре"],
            ["один", "две", "четыре", "пять"],
        )
        self.assertEqual(counts.substitutions, 1)
        self.assertEqual(counts.deletions, 1)
        self.assertEqual(counts.insertions, 1)
        self.assertEqual(counts.reference_words, 4)
        self.assertAlmostEqual(counts.rate, 0.75)

    def test_identical_text_has_no_errors(self):
        counts = word_error_rate("Мне сорок лет.", "мне сорок лет", RU)
        self.assertEqual(counts.errors, 0)
        self.assertAlmostEqual(counts.rate, 0.0)

    def test_a_filler_is_the_same_word_however_it_is_drawn_out(self):
        self.assertEqual(normalize_words("Ээ, э-э-э, э. Ммм, и-и-и!", RU), ["э", "э", "э", "м", "и"])
        self.assertEqual(normalize_words("Мама, сумма, 11.", RU), ["мама", "сумма", "11"])
        self.assertEqual(word_error_rate("Э-э, да.", "Ээ, да.", RU).errors, 0)

    def test_the_alignment_says_what_happened_to_each_word(self):
        self.assertEqual(
            alignment(["один", "два", "три", "четыре"], ["один", "две", "четыре", "пять"]),
            [("=", 0, 0), ("D", 1, None), ("S", 2, 1), ("=", 3, 2), ("I", None, 3)],
        )
        self.assertEqual(alignment([], ["да"]), [("I", None, 0)])
        self.assertEqual(alignment(["да"], []), [("D", 0, None)])


class FlagQualityTests(unittest.TestCase):
    def test_a_word_is_wrong_when_the_reference_has_another_or_none(self):
        wrong = wrong_words(
            "Я живу в Казани, ээ, давно.",
            ["Я", "живу", "тут", "в", "Рязани,", "—", "э-э,", "давно."],
            RU,
        )
        self.assertEqual(wrong, [False, False, True, False, True, None, False, False])

    def test_a_word_written_as_several_is_wrong_if_any_part_is(self):
        self.assertEqual(wrong_words("в 10 30", ["в", "10:30"], RU), [False, False])
        self.assertEqual(wrong_words("в 10 40", ["в", "10:30"], RU), [False, True])

    def test_flags_are_counted_against_the_wrong_words(self):
        wrong = [False, True, True, None, False, True]
        quality = flag_quality(wrong, [range(1, 3), range(4, 5), range(3, 4)])
        self.assertEqual(
            quality,
            {
                "words": 5,
                "wrong_words": 3,
                "flags": 3,
                "flags_on_wrong_words": 1,
                "wrong_words_with_a_flag": 2,
            },
        )

    def test_words_are_counted_by_the_band_of_their_confidence(self):
        bands = confidence_bands(
            [0.1, 0.5, 0.5, 1.0, None, 0.9],
            [True, True, False, False, True, None],
            edges=(0.0, 0.5, 0.95),
        )
        self.assertEqual(
            bands,
            [
                {"from": 0.0, "words": 1, "wrong": 1},
                {"from": 0.5, "words": 2, "wrong": 1},
                {"from": 0.95, "words": 1, "wrong": 0},
            ],
        )


class SpeakerMappingTests(unittest.TestCase):
    def test_renumbered_voices_are_matched(self):
        weights = {(1, 2): 90.0, (2, 1): 80.0, (1, 1): 5.0, (2, 2): 4.0}
        self.assertEqual(best_mapping(weights, [1, 2], [1, 2]), {1: 2, 2: 1})

    def test_extra_voice_is_left_unmatched(self):
        weights = {(1, 1): 50.0, (2, 2): 40.0, (3, 2): 1.0}
        mapping = best_mapping(weights, [1, 2, 3], [1, 2])
        self.assertEqual(mapping[1], 1)
        self.assertEqual(mapping[2], 2)
        self.assertNotIn(3, mapping)


class SpeakerTimeTests(unittest.TestCase):
    def setUp(self):
        self.reference = parse_reference(TIMECODED, RU)

    def test_perfect_attribution_with_swapped_numbers(self):
        hypothesis = [
            {"start": 0.0, "end": 3.0, "speaker": 2, "text": "Угу."},
            {"start": 3.0, "end": 20.0, "speaker": 1, "text": "А тогда."},
            {"start": 20.0, "end": 30.0, "speaker": 2, "text": "Потому что."},
        ]
        score = speaker_error_rate(self.reference, hypothesis)
        self.assertLess(score.rate, 0.01)
        self.assertEqual(score.mapping, {2: 1, 1: 2})

    def test_swapped_turn_is_counted_by_time(self):
        hypothesis = [
            {"start": 0.0, "end": 3.0, "speaker": 1, "text": "Угу."},
            {"start": 3.0, "end": 20.0, "speaker": 1, "text": "А тогда."},
            {"start": 20.0, "end": 30.0, "speaker": 2, "text": "Потому что."},
        ]
        score = speaker_error_rate(self.reference, hypothesis)
        # The first three seconds are attributed to the wrong voice — a tenth of the window.
        self.assertAlmostEqual(score.rate, 0.1, places=1)

    def test_silence_in_the_hypothesis_counts_as_an_error(self):
        hypothesis = [{"start": 0.0, "end": 3.0, "speaker": 1, "text": "Угу."}]
        score = speaker_error_rate(self.reference, hypothesis)
        self.assertGreater(score.rate, 0.85)


class DetectionTests(unittest.TestCase):
    def place(self, start, stop, cat="person", turn=0):
        return {"turn": turn, "start": start, "stop": stop, "cat": cat}

    def test_a_finding_that_overlaps_a_mark_is_a_hit_and_the_mark_is_found(self):
        scores = detection_scores([self.place(15, 26)], [self.place(10, 26)])
        self.assertEqual((scores["hits"], scores["marks_found"]), (1, 1))
        self.assertEqual((scores["precision"], scores["recall"]), (1.0, 1.0))

    def test_places_of_different_turns_do_not_meet(self):
        scores = detection_scores([self.place(0, 5, turn=1)], [self.place(0, 5)])
        self.assertEqual((scores["hits"], scores["marks_found"]), (0, 0))

    def test_misses_and_false_alarms_are_separated(self):
        scores = detection_scores(
            [self.place(0, 5), self.place(90, 95)], [self.place(0, 5), self.place(10, 15)]
        )
        self.assertEqual((scores["false_alarms"], scores["marks"] - scores["marks_found"]), (1, 1))
        self.assertEqual((scores["precision"], scores["recall"]), (0.5, 0.5))

    def test_two_findings_on_one_mark_are_both_hits(self):
        scores = detection_scores([self.place(0, 4), self.place(5, 9)], [self.place(0, 9)])
        self.assertEqual((scores["hits"], scores["marks_found"]), (2, 1))

    def test_the_category_counts_without_its_kind_among_the_marks_found(self):
        scores = detection_scores(
            [self.place(0, 5, "place:city"), self.place(10, 15, "org")],
            [self.place(0, 5, "place"), self.place(10, 15, "person"), self.place(20, 25)],
        )
        self.assertEqual(scores["category_accuracy"], 0.5)

    def test_nothing_does_not_divide_by_zero(self):
        scores = detection_scores([], [])
        self.assertEqual((scores["precision"], scores["recall"], scores["category_accuracy"]), (0.0, 0.0, 0.0))


class GroupingTests(unittest.TestCase):
    def test_groups_are_compared_in_pairs_of_the_places_both_know(self):
        reference = {"a": 1, "b": 1, "c": 2, "d": 2}
        # The program has a and b together, as the reference, and c with them.
        made = {"a": 0, "b": 0, "c": 0, "e": 5}
        self.assertEqual(grouping_scores(made, reference), {"precision": round(1 / 3, 4), "recall": 1.0})

    def test_a_share_of_nothing_is_left_out(self):
        self.assertEqual(grouping_scores({"a": 0, "b": 1}, {"a": 1, "b": 2}), {})
        self.assertEqual(grouping_scores({"a": 0, "b": 1}, {"a": 1, "b": 1}), {"recall": 0.0})


class FlagShareTests(unittest.TestCase):
    def test_the_shares_are_of_the_flags_and_of_the_wrong_words(self):
        counts = {"flags": 4, "flags_on_wrong_words": 3, "wrong_words": 10, "wrong_words_with_a_flag": 2}
        self.assertEqual(flag_scores(counts), {"precision": 0.75, "recall": 0.2})
        self.assertEqual(flag_scores(dict(counts, flags=0, wrong_words=0)), {})


class ReportTests(unittest.TestCase):
    def test_the_report_covers_the_annotated_window_with_both_numbers(self):
        reference = parse_reference(TIMECODED, RU)
        report = evaluate(
            reference,
            {
                "turns": [
                    {"start": 0.0, "end": 3.0, "speaker": 1, "text": "Угу."},
                    {"start": 3.0, "end": 20.0, "speaker": 2, "text": "А тогда."},
                    {"start": 20.0, "end": 30.0, "speaker": 1, "text": "Потому что."},
                ]
            },
            RU,
        )
        self.assertEqual(report["window_seconds"], 30.0)
        self.assertIn("wer", report["recognition"])
        self.assertIn("speaker_error_rate", report["speakers"])


if __name__ == "__main__":
    unittest.main()
