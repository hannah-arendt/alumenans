"""Personal data found in a transcript, turn by turn; what is still open
after the person's decisions; and what the program suggests for it."""

import unittest

from alumenans.detection import models
from alumenans.detection.findings import Finding, detect, open_findings
from alumenans.detection.patterns import capital_spans, contact_spans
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


class RuleTests(unittest.TestCase):
    """The rules that came from the page, one case each: the text, and what
    the rule reports in it."""

    def reported(self, spans, text):
        return {(span["cat"], text[span["start"] : span["stop"]], span["conf"]) for span in spans(text)}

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
                self.assertIn(("contact", fragment, "strong"), self.reported(contact_spans, text))
        self.assertEqual(contact_spans("в 1998 году нас было 12345 человек"), [])

    def test_the_lead_word_of_a_place_or_an_organization_stays_out(self):
        for text, category, fragment in (
            ("живу на улице Ленина, д. 5, кв. 12 давно", "place", "Ленина, д. 5, кв. 12"),
            ("из города Тверь приехали", "place", "Тверь"),
            ("г. Тверь, ул. Советская", "place", "Тверь"),
            ("г. Тверь, ул. Советская", "place", "Советская"),
            ("в компании «Ромашка и партнёры» работала", "org", "«Ромашка и партнёры»"),
            ("в фонде Вектор работала", "org", "Вектор"),
            ("это ООО «Вектор» было", "org", "ООО «Вектор»"),
        ):
            with self.subTest(text=text):
                self.assertIn((category, fragment, "strong"), self.reported(capital_spans, text))
        # Quotation marks without such a word are speech, not a name.
        self.assertEqual(capital_spans("она сказала «приходите завтра» и ушла"), [])

    def test_names(self):
        for text, fragment in (
            ("это Мария Петровна Соколова была", "Мария Петровна Соколова"),
            ("это Мария Петровна была", "Мария Петровна"),
            ("подписал Соколов А. П. вчера", "Соколов А. П."),
            ("подписал А.П. Соколов вчера", "А.П. Соколов"),
            ("а Мария Соколова знала", "Мария Соколова"),
            ("а Соколова Мария знала", "Соколова Мария"),
            ("а потом Соколову позвали", "Соколову"),
        ):
            with self.subTest(text=text):
                self.assertIn(("person", fragment, "strong"), self.reported(capital_spans, text))

    def test_a_lone_surname_is_doubted_where_the_capital_letter_proves_nothing(self):
        for text, fragment, sure in (
            ("а потом Соколов пришёл", "Соколов", "strong"),
            ("Соколов пришёл", "Соколов", "weak"),  # the start of the turn
            ("Ушли. Соколов остался", "Соколов", "weak"),  # the start of a sentence
            ("Ушли. Соколову позвали", "Соколову", "strong"),  # a form common nouns lack
            ("рядом был Магазин большой", "Магазин", "weak"),  # a common noun
            ("там Российский флаг", "Российский", "weak"),  # an adjective first of all
        ):
            with self.subTest(text=text):
                self.assertIn(("person", fragment, sure), self.reported(capital_spans, text))


class DetectTests(unittest.TestCase):
    def setUp(self):
        models.MODEL_STATE["gliner"] = "off"

    def test_findings_are_whole_words_in_the_order_of_the_text(self):
        transcript = transcript_of(
            "Меня зовут Ирина Михайлова, я работаю в компании «Ромашка».",
            "Пишите на ivan@mail.ru, мне 22 года.",
        )
        self.assertEqual(
            found_in(transcript),
            [
                ("Ирина Михайлова,", "person", "natasha"),
                ("«Ромашка».", "org", "natasha"),
                ("ivan@mail.ru,", "contact", "contact"),
                ("мне 22 года.", "age", "словарь"),
            ],
        )
        for finding in detect(transcript):
            self.assertEqual(finding.score, 1.0)

    def test_of_two_findings_on_one_word_the_surer_then_the_longer_is_kept(self):
        # The rule for surnames sees "Соколов" alone, at the start of a
        # sentence, and doubts it; the full name wins although it is one
        # finding where the rule had another.
        transcript = transcript_of("Вчера приходила Мария Петровна Соколова.")
        self.assertEqual([wording for wording, _, _ in found_in(transcript)], ["Мария Петровна Соколова."])

    def test_a_place_says_what_kind_it_is(self):
        transcript = transcript_of("Мы переехали из Грузии в город Тверь.")
        self.assertEqual(
            [(wording, category) for wording, category, _ in found_in(transcript)],
            [("Грузии", "place:country"), ("Тверь.", "place:city")],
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

    def test_the_subject_of_the_study_is_not_found(self):
        from alumenans.detection.subject import set_subject_terms

        self.addCleanup(set_subject_terms, ())
        transcript = transcript_of("Я работала в фонде Вектор.")
        self.assertIn("Вектор.", [wording for wording, _, _ in found_in(transcript)])
        set_subject_terms(["Вектор"])
        self.assertNotIn("Вектор.", [wording for wording, _, _ in found_in(transcript)])


class OpenFindingsTests(unittest.TestCase):
    def test_a_finding_is_settled_when_every_word_of_it_is_decided(self):
        transcript = transcript_of("звонила Ирина Михайлова из Казани")
        findings = [Finding((2, 3), "person", 1.0, "test"), Finding((5, 5), "place:city", 1.0, "test")]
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
            Finding((2, 3), "person", 1.0, "test"),
            Finding((6, 6), "org", 1.0, "test"),
            Finding((7, 9), "age", 1.0, "test"),
            Finding((10, 10), "person", 1.0, "test"),
            Finding((13, 13), "person", 1.0, "test"),
            Finding((16, 16), "org", 1.0, "test"),
            Finding((18, 18), "place:city", 1.0, "test"),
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
        another = Finding((1, 1), "person", 1.0, "test")
        self.assertEqual(
            self.suggested(accepted, [another]), [(["Это"], None, "person", "Персона 10")]
        )

    def test_a_part_that_fits_two_names_goes_with_the_one_that_appeared_last(self):
        transcript = transcript_of("Наталья Петрова и Наталья Сидорова пришли.", "Наталья опоздала.")
        findings = [
            Finding((1, 2), "person", 1.0, "test"),
            Finding((4, 5), "person", 1.0, "test"),
            Finding((7, 7), "person", 1.0, "test"),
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
            [(["Зарема"], 1, "person", "Персона 1"), (["Казань."], 2, "place:city", "Город 1")],
        )


if __name__ == "__main__":
    unittest.main()
