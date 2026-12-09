"""Personal data found in a transcript, turn by turn; what is still open
after the person's decisions; and what the program suggests for it."""

import os
import unittest
from unittest.mock import patch

from alumenans import languages
from alumenans.detection import detectors
from alumenans.detection.detectors import CONTACTS, Detector, Found
from alumenans.detection.findings import POLICY, Evidence, claims, detect, findings, open_findings
from alumenans.detection.suggestions import Suggestion, suggestions
from alumenans.document.interview import (
    PERSONAL_DATA,
    PROOFREADING,
    Interview,
    add_entity,
    add_mentions,
    dismiss,
    retext,
)
from alumenans.document.transcript import from_machine_turns, span_words


RU = languages.get("ru")


def transcript_of(*texts):
    """One turn per text, the speakers alternating. Words are numbered
    from 1 through the turns."""

    return from_machine_turns(
        [
            {"speaker": index % 2 + 1, "words": [{"text": text, "start": index, "end": index + 1}]}
            for index, text in enumerate(texts)
        ]
    )


def worded(transcript, spans):
    return [" ".join(word.text for word in span_words(transcript, span)) for span in spans]


def found_by(text, *detectors):
    """What the policy keeps of what these detectors say. A detector
    is given as it is, or as a list of (fragment, category) or
    (fragment, category, score), and is then named by its place."""

    def detector(rank, said):
        return Detector(str(rank), lambda turn_text: [
            Found(turn_text.index(fragment), turn_text.index(fragment) + len(fragment), category, *score)
            for fragment, category, *score in said
        ])

    detectors = [
        said if isinstance(said, Detector) else detector(rank, said)
        for rank, said in enumerate(detectors)
    ]
    transcript = transcript_of(text)
    return [
        (wording, finding.category, "+".join(claim.source for claim in finding.because))
        for finding in findings(claims(transcript, detectors), transcript)
        for wording in worded(transcript, [finding.span])
    ]


class ContactTests(unittest.TestCase):
    def test_contacts(self):
        for text, fragment in (
            ("write to ivan.petrov@mail.ru today", "ivan.petrov@mail.ru"),
            ("the page https://vk.com/id123 is there", "https://vk.com/id123"),
            ("on Telegram @ivan_petrov is there", "@ivan_petrov"),
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    [(text[item.start : item.stop], item.category) for item in CONTACTS.read(text)],
                    [(fragment, "contact")],
                )
        self.assertEqual(CONTACTS.read("in 1998 there were 12345 of us"), [])


class DetectTests(unittest.TestCase):
    def test_of_two_findings_on_one_word_the_longer_is_kept(self):
        text = "Вчера приходила Мария Петровна Соколова из Твери."
        self.assertEqual(
            found_by(
                text,
                [("Соколова", "person"), ("Твери", "place")],
                # However sure the detector of the shorter one is.
                [("Мария Петровна Соколова", "person", 0.5)],
            ),
            [("Мария Петровна Соколова", "person", "1"), ("Твери.", "place", "0")],
        )

    def test_claims_on_the_same_words_are_one_finding_of_the_category_with_most_behind_it(self):
        text = "Я читаю Вёрстку и Сигнал."
        found = found_by(
            text,
            [("Вёрстку", "person"), ("Сигнал", "person")],
            [("Вёрстку", "org")],
            [("Вёрстку", "org", 0.9), ("Сигнал", "org", 0.6)],
        )
        # Two detectors against one; one sure detector against a less sure one.
        self.assertEqual(found, [("Вёрстку", "org", "1+2"), ("Сигнал.", "person", "0")])

    def test_a_finding_rests_on_its_claims_and_has_the_highest_score_of_them(self):
        transcript = transcript_of("Мы переехали в Тверь.")
        detectors = [
            Detector("a", lambda text: [Found(15, 20, "place", 0.5)]),
            Detector("b", lambda text: [Found(15, 20, "place:city", 0.7)]),
        ]
        (finding,) = findings(claims(transcript, detectors), transcript)
        self.assertEqual((finding.span, finding.category, finding.source, finding.score), ((4, 4), "place:city", POLICY, 0.7))
        self.assertEqual(
            finding.because,
            (Evidence((4, 4), "place", "a", 0.5), Evidence((4, 4), "place:city", "b", 0.7)),
        )

    def test_a_finding_takes_the_kind_of_place_another_detector_saw_in_the_same_words(self):
        text = "Мы переехали из Грузии в Тверь, в Нижний Новгород."
        self.assertEqual(
            found_by(
                text,
                [("Грузии", "place"), ("Тверь", "org"), ("Нижний Новгород", "place")],
                [("Грузии", "place:country"), ("Тверь", "place:city", 0.8), ("Новгород", "place:city")],
            ),
            # Not the kind of another category, and not the kind of a part.
            [("Грузии", "place:country", "0+1"), ("Тверь,", "org", "0"), ("Нижний Новгород.", "place", "0")],
        )

    def test_what_speaks_against_a_category_is_counted_in(self):
        text = "Вчера приходила Мария Соколова из Твери."
        against = [("Мария", "person", -1.5), ("Соколова", "person", -1.5), ("Твери", "place", -1.5)]
        self.assertEqual(
            found_by(
                text,
                # Outweighed; left with something behind it; and what is
                # said of one word says nothing of two.
                [("Мария", "person"), ("Соколова", "person"), ("Твери", "org"), ("Мария Соколова", "person", 0.1)],
                [("Соколова", "person", 0.9), ("Твери", "place", 0.6)],
                against,
            ),
            # The place is spoken against and the organization is not.
            [("Мария Соколова", "person", "0"), ("Твери.", "org", "0")],
        )
        self.assertEqual(
            found_by(text, [("Мария", "person")], [("Соколова", "person", 0.9)], [("Соколова", "person")], against),
            [("Соколова", "person", "1+2+3")],
        )
        # What only speaks against makes no finding.
        self.assertEqual(found_by(text, against), [])

    def test_a_detector_that_fails_to_load_is_left_out_and_the_others_still_load(self):
        def broken():
            raise OSError("the model file is damaged")

        loaded = []
        failing = Detector("failing", lambda text: [Found(0, 5, "person")], load=broken)
        working = Detector("working", lambda text: [Found(15, 20, "place")], load=lambda: loaded.append(True))
        self.addCleanup(detectors._unloadable.discard, failing)
        loading = detectors.Loading()
        with patch.dict(os.environ):
            loading.run(languages.Language("xx", {}, detectors=(failing, working)))
        self.assertEqual((loading.stage, loading.error, loaded), ("failed", "the model file is damaged", [True]))
        self.assertFalse(failing.available)
        transcript = transcript_of("Мы переехали в Тверь.")
        self.assertEqual(
            [finding.span for finding in detect(transcript, languages.Language("xx", {}, detectors=(failing, working)))],
            [(4, 4)],
        )

class OpenFindingsTests(unittest.TestCase):
    def test_a_finding_is_settled_when_every_word_of_it_is_decided(self):
        transcript = transcript_of("звонила Ирина Михайлова из Казани")
        findings = [Evidence((2, 3), "person", "test"), Evidence((5, 5), "place:city", "test")]
        start = Interview(transcript=transcript)
        self.assertEqual(open_findings(start, findings), findings)

        # A mention on part of it leaves it open: the person is asked.
        part = add_entity(start, [(2, 2)], "person", "Персона 1")
        self.assertEqual(open_findings(part, findings), findings)
        whole = add_mentions(part, [(2, 3)], 1)
        self.assertEqual(open_findings(whole, findings), findings[1:])
        # A mention and a "not personal data" together cover it too.
        both = dismiss(part, [(3, 3)], PERSONAL_DATA)
        self.assertEqual(open_findings(both, findings), findings[1:])

        not_a_place = dismiss(whole, [(5, 5)], PERSONAL_DATA)
        self.assertEqual(open_findings(not_a_place, findings), [])
        # A dismissed proofreading flag on the same word settles nothing.
        self.assertEqual(open_findings(dismiss(whole, [(5, 5)], PROOFREADING), findings), findings[1:])


class SuggestionTests(unittest.TestCase):
    def setUp(self):
        # No model is downloaded here: the detectors that need one do not run.
        self.enterContext(patch("alumenans.models.Model.ready", return_value=False))

    def suggested(self, interview, findings):
        return [
            (worded(interview.transcript, suggestion.spans), suggestion.entity, suggestion.category, suggestion.pseudonym)
            for suggestion in suggestions(interview, open_findings(interview, findings), RU)
        ]

    def test_findings_that_name_one_thing_are_one_suggestion(self):
        transcript = transcript_of(
            "Это Ирина Михайлова из банка Восход, ей 40 лет.",
            "Ирину я знаю, Михайловой звонили из Восхода в Казань.",
        )
        findings = [
            Evidence((2, 3), "person", "test"),
            Evidence((6, 6), "org", "test"),
            Evidence((7, 9), "age", "test"),
            Evidence((10, 10), "person", "test"),
            Evidence((13, 13), "person", "test"),
            Evidence((16, 16), "org", "test"),
            Evidence((18, 18), "place:city", "test"),
        ]
        start = Interview(transcript=transcript)
        self.assertEqual(
            self.suggested(start, findings),
            [
                (["Ирина Михайлова", "Ирину", "Михайловой"], None, "person", "Персона 1"),
                (["Восход,", "Восхода"], None, "org", "Организация 1"),
                (["ей 40 лет."], None, "age", "[возраст]"),
                (["Казань."], None, "place:city", "Город 1"),
            ],
        )

        # Accepted for one mention only: the rest is suggested for the
        # entity that now exists, and the numbers go on from those in use.
        accepted = add_entity(start, [(2, 3)], "person", "Персона 7")
        accepted = add_entity(accepted, [(18, 18)], "person", "Персона 9")
        self.assertEqual(
            self.suggested(accepted, findings)[:2],
            [
                (["Ирину", "Михайловой"], 1, "person", "Персона 7"),
                (["Восход,", "Восхода"], None, "org", "Организация 1"),
            ],
        )
        another = Evidence((1, 1), "person", "test")
        self.assertEqual(
            self.suggested(accepted, [another]), [(["Это"], None, "person", "Персона 10")]
        )

    def test_forms_of_a_name_the_dictionary_does_not_know_are_one_suggestion(self):
        # The first guess at the base form differs between the two forms;
        # some guess agrees.
        transcript = transcript_of("Это писала Медиазона.", "Я читаю Медиазону и Медузу.")
        findings = [
            Evidence((3, 3), "org", "test"),
            Evidence((6, 6), "org", "test"),
            Evidence((8, 8), "org", "test"),
        ]
        self.assertEqual(
            self.suggested(Interview(transcript=transcript), findings),
            [
                (["Медиазона.", "Медиазону"], None, "org", "Организация 1"),
                (["Медузу."], None, "org", "Организация 2"),
            ],
        )

    def test_a_part_that_fits_two_names_goes_with_the_one_that_appeared_last(self):
        transcript = transcript_of("Наталья Петрова и Наталья Сидорова пришли.", "Наталья опоздала.")
        findings = [
            Evidence((1, 2), "person", "test"),
            Evidence((4, 5), "person", "test"),
            Evidence((7, 7), "person", "test"),
        ]
        start = Interview(transcript=transcript)
        self.assertEqual(
            self.suggested(start, findings),
            [
                (["Наталья Петрова"], None, "person", "Персона 1"),
                (["Наталья Сидорова", "Наталья"], None, "person", "Персона 2"),
            ],
        )
        decided = add_entity(start, [(1, 2)], "person", "Персона 1")
        decided = add_entity(decided, [(4, 5)], "person", "Персона 2")
        self.assertEqual(
            self.suggested(decided, findings), [(["Наталья"], 2, "person", "Персона 2")]
        )

    def test_a_decision_outlives_the_finding_and_a_new_finding_is_open(self):
        transcript = transcript_of("Вчера звонила Зарема Ахмедова из Казани.")
        interview = Interview(transcript=transcript)
        [name, place] = suggestions(interview, detect(transcript, RU), RU)
        self.assertEqual(name, Suggestion(((3, 4),), None, "person", "Персона 1"))
        interview = add_entity(interview, name.spans, name.category, name.pseudonym)
        interview = add_entity(interview, place.spans, place.category, place.pseudonym)
        self.assertEqual(open_findings(interview, detect(interview.transcript, RU)), [])

        edited = retext(interview, 1, "Вчера звонила Зарема Ахмедова из Казани. Зарема приедет в Казань.")
        self.assertEqual(len(edited.mentions), 2)
        self.assertEqual(
            self.suggested(edited, detect(edited.transcript, RU)),
            [(["Зарема"], 1, "person", "Персона 1"), (["Казань."], 2, "place", "Место 1")],
        )


if __name__ == "__main__":
    unittest.main()
