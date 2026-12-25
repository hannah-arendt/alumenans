"""The Russian pack's detectors of personal data."""

import unittest
from unittest.mock import patch

from alumenans import languages
from alumenans.anonymization.detectors import CONTACTS
from alumenans.anonymization.findings import detect

from test_detection_findings import found_by, transcript_of, worded

RU = languages.get("ru")
DETECTORS = {detector.name: detector for detector in RU.detectors}


def found(detector, text):
    return [(text[item.start : item.stop], item.category) for item in detector.read(text)]


def found_in(transcript):
    """Each finding as (its words, category, the sources it rests on)."""

    return [
        (wording, finding.category, "+".join(claim.source for claim in finding.because))
        for finding in detect(transcript, RU)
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
                found = [item for detector in (CONTACTS, DETECTORS["russian_contact"]) for item in detector.read(text)]
                self.assertEqual([(text[item.start : item.stop], item.category) for item in found], [(fragment, "contact")])
        for detector in (CONTACTS, DETECTORS["russian_contact"]):
            self.assertEqual(detector.read("в 1998 году нас было 12345 человек"), [])


class PublicNamesTests(unittest.TestCase):
    def find(self, text):
        return found(DETECTORS["public_names"], text)

    def test_the_shipped_list_has_both_categories(self):
        # If reading the sections breaks, one of the two goes missing.
        self.assertEqual(
            {category for _, category in self.find("Читаю Екатерину Шульман и Медиазону.")},
            {"person", "org"},
        )

    def test_a_name_is_found_in_any_case_form(self):
        for phrase, form in (
            ("Я слушаю Земфиру каждый день.", "Земфиру"),
            ("Мы говорили о Земфире.", "Земфире"),
            ("Земфира выступала тогда.", "Земфира"),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(self.find(phrase), [(form, "person")])

    def test_a_two_word_name_is_found_whole_and_the_longest_name_wins(self):
        # The surname alone is in the list too.
        self.assertEqual(self.find("Читаю Екатерину Шульман."), [("Екатерину Шульман", "person")])
        self.assertEqual(self.find("Читаю Шульман."), [("Шульман", "person")])

    def test_a_name_in_lower_case_is_not_a_name(self):
        # "Help needed" is a real foundation, and the same words very often
        # mean what they say.
        self.assertEqual(self.find("Здесь нужна помощь, срочно."), [])
        self.assertEqual(self.find("мне нужна вера в людей"), [])
        # At the very start of a turn too.
        self.assertEqual(self.find("нужна помощь была тогда"), [])

    def test_a_capital_letter_or_quotation_marks_make_it_a_name(self):
        self.assertEqual(self.find("Перевела в Нужна помощь."), [("Нужна помощь", "org")])
        self.assertEqual(self.find("Фонд «нужна помощь» собрал."), [("нужна помощь", "org")])


class SearchTests(unittest.TestCase):
    def setUp(self):
        # No model is downloaded here: the detectors that need one do not run.
        self.enterContext(patch("alumenans.models.Model.ready", return_value=False))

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

    def test_a_single_russian_word_that_is_not_a_noun_or_an_adjective_is_not_a_name(self):
        self.assertEqual(
            found_by(
                "Пойдём завтра, Ирина. Идите Лесом. А-а, О'кей.",
                [("Пойдём", "person"), ("завтра", "place:city"), ("Ирина", "person"),
                 # Tested: one word, a person or a place. Not tested: an
                 # organization, and several words.
                 ("Идите", "org"), ("Идите Лесом", "person"), ("О'кей", "person")],
                # Two detectors that agree do not outweigh it.
                [("завтра", "place", 0.9), ("А-а", "person", 0.9)],
                [("А-а", "person")],
                DETECTORS["part_of_speech"],
            ),
            [("Ирина.", "person", "0"), ("Идите Лесом.", "person", "0")],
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


if __name__ == "__main__":
    unittest.main()
