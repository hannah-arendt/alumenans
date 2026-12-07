"""Personal data found in a transcript, turn by turn; what is still open
after the person's decisions; and what the program suggests for it."""

import unittest
from unittest.mock import patch

from alumenans.detection import models
from alumenans.detection.findings import Finding, detect, open_findings
from alumenans.detection.patterns import contact_spans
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


def found_in(transcript):
    """Each finding as (its words, category, source)."""

    return [
        (wording, finding.category, finding.source)
        for finding in detect(transcript)
        for wording in worded(transcript, [finding.span])
    ]


class ContactTests(unittest.TestCase):
    def test_contacts(self):
        for text, fragment in (
            ("пишите на ivan.petrov@mail.ru сегодня", "ivan.petrov@mail.ru"),
            ("вот https://vk.com/id123 страница", "https://vk.com/id123"),
            ("страница вк.com/ivan есть", "вк.com/ivan"),
            ("звоните +7 (999) 123-45-67.", "+7 (999) 123-45-67"),
            ("звоните 8 999 123 45 67 вечером", "8 999 123 45 67"),
            ("в телеграме @ivan_petrov есть", "@ivan_petrov"),
            ("снилс 123-456-789 01 у меня", "123-456-789 01"),
            ("мой ИНН 770123456789 такой", "ИНН 770123456789"),
            ("паспорт 45 08 123456 выдан", "паспорт 45 08 123456"),
        ):
            with self.subTest(text=text):
                self.assertIn(fragment, [text[span["start"] : span["stop"]] for span in contact_spans(text)])
        self.assertEqual(contact_spans("в 1998 году нас было 12345 человек"), [])


class DetectTests(unittest.TestCase):
    def setUp(self):
        models.MODEL_STATE["gliner"] = "off"

    def test_findings_are_whole_words_in_the_order_of_the_text(self):
        transcript = transcript_of(
            "Меня зовут Ирина Михайлова, я работаю в компании «Ромашка».",
            "Пишите на ivan@mail.ru.",
        )
        self.assertEqual(
            found_in(transcript),
            [
                ("Ирина Михайлова,", "person", "natasha"),
                ("«Ромашка».", "org", "natasha"),
                ("ivan@mail.ru.", "contact", "contact"),
            ],
        )

    def found_by(self, text, *sources):
        """What `detect` keeps of what these sources return: each source is
        a list of (fragment, category), and is named by its place."""

        def source(rank, found):
            return lambda turn_text: [
                {"start": turn_text.index(fragment), "stop": turn_text.index(fragment) + len(fragment),
                 "cat": category, "by": str(rank)}
                for fragment, category in found
            ]

        with patch("alumenans.detection.findings.SOURCES", tuple(source(*item) for item in enumerate(sources))):
            return found_in(transcript_of(text))

    def test_of_two_findings_on_one_word_the_longer_then_the_earlier_source_is_kept(self):
        text = "Вчера приходила Мария Петровна Соколова из Твери."
        self.assertEqual(
            self.found_by(
                text,
                [("Соколова", "person"), ("Твери", "place")],
                [("Мария Петровна Соколова", "person"), ("Твери", "org")],
            ),
            [("Мария Петровна Соколова", "person", "1"), ("Твери.", "place", "0")],
        )

    def test_a_finding_takes_the_kind_of_place_another_source_saw_in_the_same_words(self):
        text = "Мы переехали из Грузии в Тверь, в Нижний Новгород."
        self.assertEqual(
            self.found_by(
                text,
                [("Грузии", "place"), ("Тверь", "org"), ("Нижний Новгород", "place")],
                [("Грузии", "place:country"), ("Тверь", "place:city"), ("Новгород", "place:city")],
            ),
            # Not the kind of another category, and not the kind of a part.
            [("Грузии", "place:country", "0"), ("Тверь,", "org", "0"), ("Нижний Новгород.", "place", "0")],
        )

    def test_a_single_word_that_is_not_a_noun_or_an_adjective_is_not_a_name(self):
        self.assertEqual(
            self.found_by("Пойдём завтра, Ирина.", [("Пойдём", "person"), ("завтра", "place:city"), ("Ирина", "person")]),
            [("Ирина.", "person", "0")],
        )

    def test_a_wording_found_once_is_found_in_every_turn(self):
        # A lone "Zarema" in a turn of its own is not recognized; the same
        # word in a sentence is. The repeat is letter for letter: not the
        # word in lower case, and not a part of a longer name.
        transcript = transcript_of("Зарема.", "Вчера звонила Зарема из Казани.", "Зарема, да.", "зарема")
        self.assertEqual(
            [(wording, source) for wording, category, source in found_in(transcript) if category == "person"],
            [("Зарема.", "repeat"), ("Зарема", "natasha"), ("Зарема,", "repeat")],
        )
        transcript = transcript_of("Вчера звонила Зарема Ахмедова из Казани.", "Зарема, да.")
        self.assertEqual(
            [wording for wording, category, _ in found_in(transcript) if category == "person"],
            ["Зарема Ахмедова"],
        )


class OpenFindingsTests(unittest.TestCase):
    def test_a_finding_is_settled_when_every_word_of_it_is_decided(self):
        transcript = transcript_of("звонила Ирина Михайлова из Казани")
        findings = [Finding((2, 3), "person", "test"), Finding((5, 5), "place:city", "test")]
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
        models.MODEL_STATE["gliner"] = "off"

    def suggested(self, interview, findings):
        return [
            (worded(interview.transcript, suggestion.spans), suggestion.entity, suggestion.category, suggestion.pseudonym)
            for suggestion in suggestions(interview, open_findings(interview, findings))
        ]

    def test_findings_that_name_one_thing_are_one_suggestion(self):
        transcript = transcript_of(
            "Это Ирина Михайлова из банка Восход, ей 40 лет.",
            "Ирину я знаю, Михайловой звонили из Восхода в Казань.",
        )
        findings = [
            Finding((2, 3), "person", "test"),
            Finding((6, 6), "org", "test"),
            Finding((7, 9), "age", "test"),
            Finding((10, 10), "person", "test"),
            Finding((13, 13), "person", "test"),
            Finding((16, 16), "org", "test"),
            Finding((18, 18), "place:city", "test"),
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
        another = Finding((1, 1), "person", "test")
        self.assertEqual(
            self.suggested(accepted, [another]), [(["Это"], None, "person", "Персона 10")]
        )

    def test_forms_of_a_name_the_dictionary_does_not_know_are_one_suggestion(self):
        # The first guess at the base form differs between the two forms;
        # some guess agrees.
        transcript = transcript_of("Это писала Медиазона.", "Я читаю Медиазону и Медузу.")
        findings = [
            Finding((3, 3), "org", "test"),
            Finding((6, 6), "org", "test"),
            Finding((8, 8), "org", "test"),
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
            Finding((1, 2), "person", "test"),
            Finding((4, 5), "person", "test"),
            Finding((7, 7), "person", "test"),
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
        [name, place] = suggestions(interview, detect(transcript))
        self.assertEqual(name, Suggestion(((3, 4),), None, "person", "Персона 1"))
        interview = add_entity(interview, name.spans, name.category, name.pseudonym)
        interview = add_entity(interview, place.spans, place.category, place.pseudonym)
        self.assertEqual(open_findings(interview, detect(interview.transcript)), [])

        edited = retext(interview, 1, "Вчера звонила Зарема Ахмедова из Казани. Зарема приедет в Казань.")
        self.assertEqual(len(edited.mentions), 2)
        self.assertEqual(
            self.suggested(edited, detect(edited.transcript)),
            [(["Зарема"], 1, "person", "Персона 1"), (["Казань."], 2, "place", "Место 1")],
        )


if __name__ == "__main__":
    unittest.main()
