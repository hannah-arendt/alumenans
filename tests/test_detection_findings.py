"""Personal data found in a transcript, turn by turn; what is still open
after the person's decisions; and the groups it is shown in."""

import unittest
from dataclasses import replace
from functools import cache

from alumenans import languages, lexicon
from alumenans.anonymization.detectors import CONTACTS, Detector, DetectorsError, Found, against, fillers
from alumenans.anonymization.findings import POLICY, Evidence, claims, detect, findings, open_findings
from alumenans.anonymization import groups as key
from alumenans.anonymization.groups import groups, mark, masks
from alumenans.document.editing import EditError
from alumenans.document.interview import (
    Hint,
    Interview,
    Masked,
    Visible,
    add_entity,
    add_mentions,
    dismiss,
    keep_apart,
    name_speaker,
    rename,
    retext,
    set_category,
    set_decision,
)
from alumenans.document.transcript import from_machine_turns, span_words


RU = languages.get("ru")


@cache
def without_models(language):
    """The language with only the detectors that need no model. A test
    searches with it, so that it finds the same wherever it runs."""

    return replace(language, detectors=tuple(d for d in language.detectors if not d.models))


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

    def test_an_answer_that_is_less_sure_than_the_threshold_of_its_detector_is_no_claim(self):
        transcript = transcript_of("We moved to Tver.")

        def heard(threshold, score):
            detector = Detector("a", lambda text: [Found(12, 16, "place", score)], threshold=threshold)
            return [claim.score for claim in claims(transcript, [detector])]

        self.assertEqual(heard(0.6, 0.5), [])
        self.assertEqual(heard(0.5, 0.5), [0.5])
        # A detector that speaks against is as sure as its score is far from zero.
        self.assertEqual(heard(0.6, -0.7), [-0.7])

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

class AgainstTests(unittest.TestCase):
    def test_a_word_that_is_spoken_against_is_no_finding_though_two_detectors_agree(self):
        self.assertEqual(
            found_by(
                "Well, Anna called Tver.",
                [("Well", "person"), ("Anna", "person"), ("Tver", "person")],
                [("Well", "person", 0.9), ("Tver", "place", 0.9)],
                # It speaks against a person only, so the place stays.
                against("not_a_name", lambda word: word in ("Well", "Tver"), ("person",)),
            ),
            [("Anna", "person", "0"), ("Tver.", "place", "1")],
        )

    def test_only_a_single_word_is_tested_and_without_the_punctuation_at_its_edges(self):
        tested = []
        detector = against("all", lambda word: tested.append(word) or True, ("person",))
        text = 'Well, "um" in the 22-nd half-way yes/no.'
        found = detector.read(text)
        # Not a number with an ending, and not two words written together.
        self.assertEqual(tested, ["Well", "um", "in", "the", "half-way"])
        # What it speaks against is everything between two spaces.
        self.assertEqual([text[item.start : item.stop] for item in found], ["Well,", '"um"', "in", "the", "half-way"])
        self.assertTrue(all(item.score < 0 and item.category == "person" for item in found))

    def test_a_filler_is_not_personal_data_of_any_category(self):
        language = languages.Language("xx", {}, fillers=frozenset({"um"}))
        self.assertEqual(
            found_by(
                "Umm, Anna called u-um yesterday.",
                [("Umm", "person"), ("Anna", "person"), ("u-um", "org")],
                [("Umm", "person", 0.9), ("u-um", "org", 0.9)],
                fillers(lambda word: lexicon.filler(word, language) is not None),
            ),
            [("Anna", "person", "0")],
        )


class OpenFindingsTests(unittest.TestCase):
    def test_a_finding_is_settled_when_every_word_of_it_is_decided(self):
        transcript = transcript_of("звонила Ирина Михайлова из Казани")
        findings = [Evidence((2, 3), "person", "test"), Evidence((5, 5), "place:city", "test")]
        start = Interview(transcript=transcript)
        self.assertEqual(open_findings(start, findings), findings)

        # A mention on part of it leaves it open: the person is asked.
        part = add_entity(start, [(2, 2)], "person", Masked("Персона 1"))
        self.assertEqual(open_findings(part, findings), findings)
        whole = add_mentions(part, [(2, 3)], 1)
        self.assertEqual(open_findings(whole, findings), findings[1:])
        # A mention and a "not personal data" together cover it too.
        both = dismiss(part, [(3, 3)], Hint.PERSONAL_DATA)
        self.assertEqual(open_findings(both, findings), findings[1:])

        not_a_place = dismiss(whole, [(5, 5)], Hint.PERSONAL_DATA)
        self.assertEqual(open_findings(not_a_place, findings), [])
        # A dismissed proofreading flag on the same word settles nothing.
        self.assertEqual(open_findings(dismiss(whole, [(5, 5)], Hint.PROOFREADING), findings), findings[1:])


class GroupTests(unittest.TestCase):
    def grouped(self, interview, findings):
        """Each group as (its fixed occurrences, its free occurrences, its entity,
        its category, its pseudonym)."""

        return [
            (
                [occurrence.text for occurrence in group.occurrences if occurrence.fixed],
                [occurrence.text for occurrence in group.occurrences if not occurrence.fixed],
                group.entity and group.entity.id,
                group.category,
                group.pseudonym,
            )
            for group in groups(interview, open_findings(interview, findings), RU)
        ]

    def test_findings_that_name_one_thing_are_one_group(self):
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
            self.grouped(start, findings),
            [
                ([], ["Ирина Михайлова", "Ирину", "Михайловой"], None, "person", "Персона 1"),
                ([], ["Восход,", "Восхода"], None, "org", "Организация 1"),
                ([], ["ей 40 лет."], None, "age", "[возраст]"),
                ([], ["Казань."], None, "place:city", "Город 1"),
            ],
        )

        # Saved with one occurrence only: the rest shows in the entity, as new.
        saved = add_entity(start, [(2, 3)], "person", Masked("Персона 7"))
        saved = add_entity(saved, [(18, 18)], "person", Visible())
        another = Evidence((1, 1), "person", "test")
        self.assertEqual(
            self.grouped(saved, [another, *findings]),
            [
                ([], ["Это"], None, "person", "Персона 1"),
                (["Ирина Михайлова"], ["Ирину", "Михайловой"], 1, "person", "Персона 7"),
                ([], ["Восход,", "Восхода"], None, "org", "Организация 1"),
                ([], ["ей 40 лет."], None, "age", "[возраст]"),
                (["Казань."], [], 2, "person", "Персона 2"),
            ],
        )
        self.assertEqual(masks(groups(saved, findings, RU)), {1: "Персона 7"})

    def test_forms_of_a_name_the_dictionary_does_not_know_are_one_group(self):
        # The first guess at the base form differs between the two forms;
        # some guess agrees.
        transcript = transcript_of("Это писала Медиазона.", "Я читаю Медиазону и Медузу.")
        findings = [
            Evidence((3, 3), "org", "test"),
            Evidence((6, 6), "org", "test"),
            Evidence((8, 8), "org", "test"),
        ]
        self.assertEqual(
            self.grouped(Interview(transcript=transcript), findings),
            [
                ([], ["Медиазона.", "Медиазону"], None, "org", "Организация 1"),
                ([], ["Медузу."], None, "org", "Организация 2"),
            ],
        )

    def test_a_part_that_fits_two_names_goes_with_the_nearest_before_it(self):
        transcript = transcript_of("Наталья опоздала.", "Наталья Петрова и Наталья Сидорова пришли.", "Наталья тоже.")
        findings = [
            Evidence((1, 1), "person", "test"),
            Evidence((3, 4), "person", "test"),
            Evidence((6, 7), "person", "test"),
            Evidence((9, 9), "person", "test"),
        ]
        start = Interview(transcript=transcript)
        # Among free occurrences: with no whole name before it, the first after it.
        self.assertEqual(
            self.grouped(start, findings),
            [
                ([], ["Наталья", "Наталья Петрова"], None, "person", "Персона 1"),
                ([], ["Наталья Сидорова", "Наталья"], None, "person", "Персона 2"),
            ],
        )
        saved = add_entity(start, [(3, 4)], "person")
        saved = add_entity(saved, [(6, 7)], "person")
        # With no occurrence before it, the first after it.
        self.assertEqual(
            self.grouped(saved, findings),
            [
                (["Наталья Петрова"], ["Наталья"], 1, "person", "Персона 1"),
                (["Наталья Сидорова"], ["Наталья"], 2, "person", "Персона 2"),
            ],
        )

    def test_an_occurrence_moved_out_of_an_entity_stays_out_of_it(self):
        transcript = transcript_of("Наталья Петрова и Наталья Сидорова пришли.", "Наталья опоздала.")
        findings = [
            Evidence((1, 2), "person", "test"),
            Evidence((4, 5), "person", "test"),
            Evidence((7, 7), "person", "test"),
        ]
        saved = add_entity(Interview(transcript=transcript), [(1, 2)], "person")
        saved = add_entity(saved, [(4, 5), (7, 7)], "person")
        # Out of the second, it reads like the first; out of both, like nothing.
        once = keep_apart(saved, 2, [(7, 7)])
        self.assertEqual(
            self.grouped(once, findings),
            [
                (["Наталья Петрова"], ["Наталья"], 1, "person", "Персона 1"),
                (["Наталья Сидорова"], [], 2, "person", "Персона 2"),
            ],
        )
        twice = keep_apart(add_mentions(once, [(7, 7)], 1), 1, [(7, 7)])
        self.assertEqual(
            self.grouped(twice, findings)[2], ([], ["Наталья"], None, "person", "Персона 3")
        )
        # A finding that only shares a word with what was moved out is out too.
        longer = retext(once, 2, "Наталья Ивановна опоздала.")
        [finding] = [Evidence((7, longer.transcript.turns[1].words[1].id), "person", "test")]
        self.assertEqual(self.grouped(longer, [finding])[0][1], [])

    def test_an_occurrence_reads_like_an_entity_of_its_own_category_only(self):
        transcript = transcript_of("Работала в Восходе.", "Восход закрыли, а Восход встаёт.")
        findings = [Evidence((3, 3), "org", "test"), Evidence((4, 4), "org", "test")]
        saved = add_entity(Interview(transcript=transcript), [(3, 3)], "org")
        self.assertEqual(len(self.grouped(saved, findings)), 1)
        # The person says it is a place: what is found as an organization
        # is no longer taken for it.
        self.assertEqual(len(self.grouped(set_category(saved, 1, "place:city"), findings)), 2)

    def test_a_speakers_name_is_an_occurrence_before_their_turns(self):
        transcript = transcript_of("Вы Зарема?", "Да, Зарема Ахмедова.", "Спасибо.")
        findings = [Evidence((2, 2), "person", "test"), Evidence((4, 5), "person", "test")]
        named = name_speaker(Interview(transcript=transcript), 2, "Зарема")
        [group] = groups(named, findings, RU)
        self.assertEqual(
            [(occurrence.span, occurrence.speaker, occurrence.text, occurrence.fixed) for occurrence in group.occurrences],
            [((2, 2), None, "Зарема?", False), (None, 2, "Зарема", False), ((4, 5), None, "Зарема Ахмедова.", False)],
        )
        # Whichever is saved first, the other shows with it.
        by_text = add_entity(named, [(4, 5)], "person")
        self.assertEqual(
            self.grouped(by_text, findings),
            [(["Зарема Ахмедова."], ["Зарема?", "Зарема"], 1, "person", "Персона 1")],
        )
        by_name = add_entity(named, [], "person", speakers=[2])
        self.assertEqual(
            self.grouped(by_name, findings),
            [(["Зарема"], ["Зарема?", "Зарема Ахмедова."], 1, "person", "Персона 1")],
        )
        # Moved out, the name is a group of its own.
        out = keep_apart(add_mentions(by_text, [], 1, speakers=[2]), 1, speakers=[2])
        self.assertEqual(self.grouped(out, [])[0], ([], ["Зарема"], None, "person", "Персона 1"))
        # A name that reads like nothing in the text stands alone.
        other = name_speaker(named, 1, "Анна")
        self.assertEqual(self.grouped(other, findings)[0], ([], ["Анна"], None, "person", "Персона 1"))

    def test_a_pseudonym_nobody_typed_follows_the_category_and_the_order_of_the_text(self):
        transcript = transcript_of("Иван из Казани звал Петра и Анну в Тверь.")
        findings = [
            Evidence((1, 1), "person", "test"),
            Evidence((3, 3), "place", "test"),
            Evidence((5, 5), "person", "test"),
            Evidence((7, 7), "person", "test"),
            Evidence((9, 9), "place", "test"),
        ]

        def pseudonyms(interview):
            return [group.pseudonym for group in groups(interview, open_findings(interview, findings), RU)]

        start = Interview(transcript=transcript)
        self.assertEqual(pseudonyms(start), ["Персона 1", "Место 1", "Персона 2", "Персона 3", "Место 2"])
        # Whatever is decided first.
        last = add_entity(start, [(7, 7)], "person")
        self.assertEqual(pseudonyms(last), pseudonyms(start))
        # A typed one is kept, and its number skipped.
        typed = set_decision(last, 1, Masked("Персона 1"))
        self.assertEqual(pseudonyms(typed), ["Персона 2", "Место 1", "Персона 3", "Персона 1", "Место 2"])
        # One left visible takes no number, and is told last what it would get.
        visible = add_entity(last, [(1, 1)], "person", Visible())
        self.assertEqual(pseudonyms(visible), ["Персона 3", "Место 1", "Персона 1", "Персона 2", "Место 2"])
        self.assertEqual(masks(groups(visible, [], RU)), {1: "Персона 1"})
        # It follows the category.
        city = set_category(add_entity(start, [(9, 9)], "place"), 1, "place:city")
        self.assertEqual(pseudonyms(city)[-1], "Город 1")

    def test_words_marked_by_hand_are_fixed_in_an_entity_that_reads_alike_or_a_new_one(self):
        transcript = transcript_of("Ирина Михайлова и Ирине звонили из Восхода.")
        start = add_entity(Interview(transcript=transcript), [(1, 2)], "person")
        known, entity = mark(start, (4, 4), "person", RU)
        self.assertEqual(entity, 1)
        self.assertEqual({mention.entity for mention in known.mentions}, {1})
        new, entity = mark(start, (7, 7), "org", RU)
        self.assertEqual(entity, 2)
        self.assertEqual(new.entities[2].decision, Masked())
        # Not in one of another category, and not in one it was moved out of.
        self.assertEqual(mark(start, (4, 4), "org", RU)[0].entities.keys(), {1, 2})
        out = keep_apart(known, 1, [(4, 4)])
        self.assertEqual(mark(out, (4, 4), "person", RU)[0].entities.keys(), {1, 2})

    def test_a_decision_outlives_the_finding_and_a_new_finding_is_open(self):
        transcript = transcript_of("Вчера звонила Зарема Ахмедова из Казани.")
        interview = Interview(transcript=transcript)
        [name, place] = groups(interview, detect(transcript, without_models(RU)), RU)
        self.assertEqual((name.occurrences[0].span, name.category, name.pseudonym), ((3, 4), "person", "Персона 1"))
        interview = add_entity(interview, [(3, 4)], name.category)
        interview = add_entity(interview, [place.occurrences[0].span], place.category)
        self.assertEqual(open_findings(interview, detect(interview.transcript, without_models(RU))), [])

        edited = retext(interview, 1, "Вчера звонила Зарема Ахмедова из Казани. Зарема приедет в Казань.")
        self.assertEqual(len(edited.mentions), 2)
        self.assertEqual(
            self.grouped(edited, detect(edited.transcript, without_models(RU))),
            [
                (["Зарема Ахмедова"], ["Зарема"], 1, "person", "Персона 1"),
                (["Казани."], ["Казань."], 2, "place", "Место 1"),
            ],
        )


class CommandTests(unittest.TestCase):
    """What a person does to a group of the anonymization key."""

    def setUp(self):
        transcript = transcript_of(
            "Наталья Орлова и Вера пришли.", "Наталью я знаю, Веру тоже.", "Орлова из Твери, а надежда осталась."
        )
        self.findings = [
            Evidence((1, 2), "person", "test"),
            Evidence((4, 4), "person", "test"),
            Evidence((6, 6), "person", "test"),
            Evidence((9, 9), "person", "test"),
            Evidence((11, 11), "person", "test"),
            Evidence((13, 13), "place", "test"),
        ]
        self.start = name_speaker(Interview(transcript=transcript), 2, "Вера")

    def shown(self, interview):
        """Each group as (its key, its decision, the keys of its occurrences with
        a "?" after a free one)."""

        return [
            (
                group.key,
                group.entity and group.entity.decision,
                [occurrence.key + ("" if occurrence.fixed else "?") for occurrence in group.occurrences],
            )
            for group in groups(interview, open_findings(interview, self.findings), RU)
        ]

    def test_a_group_is_called_by_its_entity_or_its_first_occurrence(self):
        self.assertEqual(
            self.shown(self.start),
            [
                ("w1-2", None, ["w1-2?", "w6-6?", "w11-11?"]),
                ("w4-4", None, ["w4-4?", "s2?", "w9-9?"]),
                ("w13-13", None, ["w13-13?"]),
            ],
        )

    def test_a_group_saved_for_the_first_time_is_masked_with_every_occurrence_it_shows(self):
        masked, entity = key.mask(self.start, self.findings, RU, "w4-4", None)
        self.assertEqual(entity, 1)
        self.assertEqual(self.shown(masked)[1], ("e1", Masked(), ["w4-4", "s2", "w9-9"]))
        self.assertEqual(masked.speakers[2].entity, 1)
        # Typing the pseudonym that is worked out is typing none.
        same, _ = key.mask(self.start, self.findings, RU, "w4-4", " Персона  2 ")
        self.assertEqual(same.entities[1].decision, Masked())
        typed, _ = key.mask(self.start, self.findings, RU, "w4-4", "Соседка")
        self.assertEqual(typed.entities[1].decision, Masked("Соседка"))
        # Masked again with none, it keeps what was typed.
        self.assertIs(key.mask(typed, self.findings, RU, "e1", None)[0], typed)
        visible, _ = key.leave_visible(typed, self.findings, RU, "e1")
        self.assertEqual(visible.entities[1].decision, Visible())
        self.assertEqual(key.mask(visible, self.findings, RU, "e1", None)[0].entities[1].decision, Masked())
        with self.assertRaises(EditError):
            key.mask(self.start, self.findings, RU, "e7", None)

    def test_a_new_occurrence_waits_until_it_is_taken_in(self):
        saved = add_entity(self.start, [(1, 2)], "person", Visible())
        self.assertEqual(self.shown(saved)[0], ("e1", Visible(), ["w1-2", "w6-6?", "w11-11?"]))
        # A change of category saves nothing but the category.
        place, _ = key.set_category(saved, self.findings, RU, "e1", "org")
        self.assertEqual(len(place.mentions), 1)
        taken, _ = key.take_in(saved, self.findings, RU, "e1")
        self.assertEqual(self.shown(taken)[0], ("e1", Visible(), ["w1-2", "w6-6", "w11-11"]))
        # Deciding takes them in too.
        masked, _ = key.mask(saved, self.findings, RU, "e1", None)
        self.assertEqual(self.shown(masked)[0], ("e1", Masked(), ["w1-2", "w6-6", "w11-11"]))
        # Of a group nobody saved, a change of category saves it, masked.
        town, entity = key.set_category(self.start, self.findings, RU, "w13-13", "place:city")
        self.assertEqual(town.entities[entity].category, "place:city")
        self.assertEqual(town.entities[entity].decision, Masked())

    def test_joined_groups_are_one_saved_group_with_the_decision_of_the_one_joined_into(self):
        # Neither was saved: the one joined into is, masked.
        both, entity = key.join(self.start, self.findings, RU, "w13-13", "w4-4")
        self.assertEqual(
            self.shown(both)[1], ("e1", Masked(), ["w4-4", "s2", "w9-9", "w13-13"])
        )
        self.assertEqual(both.entities[entity].category, "person")
        # Both were: the one joined into keeps its decision, the other's name comes along.
        saved = add_entity(self.start, [(1, 2)], "person", Visible())
        saved = rename(add_entity(saved, [(4, 4)], "person", Masked("Соседка")), 2, "Vera next door")
        joined, entity = key.join(saved, self.findings, RU, "e2", "e1")
        self.assertEqual(entity, 1)
        self.assertEqual(joined.entities, {1: saved.entities[1].__class__(1, "person", Visible(), "Vera next door")})
        self.assertEqual(
            self.shown(joined)[0][2], ["w1-2", "w4-4", "s2", "w6-6", "w9-9", "w11-11"]
        )
        with self.assertRaises(EditError):
            key.join(saved, self.findings, RU, "e1", "e1")

    def test_an_occurrence_moved_out_is_free_again_and_lands_by_how_it_reads(self):
        # Out of a group nobody saved: the group is saved, masked, without it.
        out, entity = key.move_out(self.start, self.findings, RU, "w11-11")
        self.assertEqual(entity, 1)
        self.assertEqual(
            self.shown(out)[:1] + self.shown(out)[2:3],
            [("e1", Masked(), ["w1-2", "w6-6"]), ("w11-11", None, ["w11-11?"])],
        )
        # A speaker's name too.
        named, _ = key.move_out(self.start, self.findings, RU, "s2")
        self.assertEqual(self.shown(named)[1:3], [("e1", Masked(), ["w4-4", "w9-9"]), ("s2", None, ["s2?"])])
        # Where another saved group reads like it, it waits there as new.
        two = add_entity(self.start, [(6, 6), (11, 11)], "person")
        two = add_entity(two, [(1, 2)], "person", Visible())
        moved, entity = key.move_out(two, self.findings, RU, "w6-6")
        self.assertEqual(entity, 1)
        self.assertEqual(
            self.shown(moved)[:3],
            [("e2", Visible(), ["w1-2", "w6-6?"]), ("w4-4", None, ["w4-4?", "s2?", "w9-9?"]), ("e1", Masked(), ["w11-11"])],
        )
        with self.assertRaises(EditError):
            key.move_out(moved, self.findings, RU, "w11-11")  # the only occurrence it has
        with self.assertRaises(EditError):
            key.move_out(moved, self.findings, RU, "w99-99")

    def test_a_new_occurrence_of_a_saved_group_is_moved_out_without_having_been_in_it(self):
        saved = add_entity(self.start, [(1, 2)], "person", Visible())
        saved = add_entity(saved, [(4, 4)], "person")
        self.assertEqual(self.shown(saved)[:2], [
            ("e1", Visible(), ["w1-2", "w6-6?", "w11-11?"]), ("e2", Masked(), ["w4-4", "s2?", "w9-9?"]),
        ])
        out, entity = key.move_out(saved, self.findings, RU, "w6-6")
        self.assertEqual((entity, out.mentions, len(out.aparts)), (1, saved.mentions, 1))
        self.assertEqual(self.shown(out)[0], ("e1", Visible(), ["w1-2", "w11-11?"]))
        self.assertIn(("w6-6", None, ["w6-6?"]), self.shown(out))
        # A speaker's name that waits as new.
        name, entity = key.move_out(saved, self.findings, RU, "s2")
        self.assertEqual((entity, name.speakers[2].apart), (2, {2}))
        self.assertIn(("s2", None, ["s2?"]), self.shown(name))

    def test_a_new_occurrence_that_lies_over_a_fixed_one_is_moved_out_and_replaces_it_when_saved(self):
        saved = add_entity(self.start, [(1, 1)], "person")
        self.assertEqual(self.shown(saved)[0], ("e1", Masked(), ["w1-1", "w1-2?", "w6-6?"]))
        out, _ = key.move_out(saved, self.findings, RU, "w1-2")
        # The longer wording is another group now; the short occurrence is still fixed.
        self.assertEqual(self.shown(out)[:2], [("e1", Masked(), ["w1-1", "w6-6?"]), ("w1-2", None, ["w1-2?", "w11-11?"])])
        # Masked, it takes the place of the short one: no word is in two saved occurrences.
        masked, entity = key.mask(out, self.findings, RU, "w1-2", None)
        self.assertEqual(self.shown(masked)[0], (f"e{entity}", Masked(), ["w1-2", "w6-6?", "w11-11"]))
        self.assertEqual(masked.entities.keys(), {entity})

    def test_a_new_occurrence_that_is_not_personal_data_leaves_the_fixed_one_it_lies_over(self):
        saved = add_entity(self.start, [(1, 1)], "person")
        self.assertEqual(self.shown(saved)[0], ("e1", Masked(), ["w1-1", "w1-2?", "w6-6?"]))
        thrown = key.dismiss(saved, self.findings, [(1, 2)])
        self.assertEqual(self.shown(thrown)[0], ("e1", Masked(), ["w1-1", "w6-6?"]))

    def test_words_no_detector_found_are_fixed_again_when_moved_out(self):
        marked, _ = mark(mark(self.start, (15, 15), "person", RU)[0], (3, 3), "person", RU)
        marked = add_mentions(marked, [(3, 3)], 1)
        self.assertEqual(self.shown(marked)[1], ("e1", Masked(), ["w3-3", "w15-15"]))
        out, entity = key.move_out(marked, self.findings, RU, "w3-3")
        self.assertEqual(entity, 1)
        self.assertEqual(
            [shown for shown in self.shown(out) if shown[0].startswith("e")],
            [("e3", Masked(), ["w3-3"]), ("e1", Masked(), ["w15-15"])],
        )

    def test_an_occurrence_put_into_a_group_is_fixed_there_and_both_groups_are_saved(self):
        moved, about = key.move_occurrence(self.start, self.findings, RU, "w11-11", "w4-4")
        self.assertEqual(about, 1)
        self.assertEqual(
            self.shown(moved)[:2],
            [("e1", Masked(), ["w1-2", "w6-6"]), ("e2", Masked(), ["w4-4", "s2", "w9-9", "w11-11"])],
        )
        # The only occurrence of its group: that group is gone, and the step is
        # about the one it went to. The speaker's name goes like any occurrence.
        town, about = key.move_occurrence(moved, self.findings, RU, "w13-13", "e1")
        self.assertEqual((about, len(self.shown(town))), (1, 2))
        name, _ = key.move_occurrence(town, self.findings, RU, "s2", "e1")
        self.assertEqual(name.speakers[2].entity, 1)
        # Back into a group it was moved out of: what was said later wins.
        out, _ = key.move_out(moved, self.findings, RU, "w6-6")
        self.assertEqual(len(out.aparts), 1)
        back, _ = key.move_occurrence(out, self.findings, RU, "w6-6", "e1")
        self.assertEqual((back.aparts, self.shown(back)[0]), (frozenset(), ("e1", Masked(), ["w1-2", "w6-6"])))
        with self.assertRaises(EditError):
            key.move_occurrence(moved, self.findings, RU, "w4-4", "e2")

    def test_a_renamed_group_is_saved(self):
        named, entity = key.rename(self.start, self.findings, RU, "w13-13", " the  town ")
        self.assertEqual(named.entities[entity].name, "the town")
        self.assertEqual(named.entities[entity].decision, Masked())
        self.assertEqual(key.rename(named, self.findings, RU, "e1", "")[0].entities[1].name, None)

    def test_the_group_a_step_changed_is_the_first_that_differs(self):
        before = groups(self.start, self.findings, RU)
        masked, _ = key.mask(self.start, self.findings, RU, "w4-4", None)
        after = groups(masked, open_findings(masked, self.findings), RU)
        self.assertEqual(key.differing(before, after).key, "e1")
        self.assertEqual(key.differing(after, before).key, "w4-4")
        self.assertIsNone(key.differing(before, before))
        # Numbers that only shifted do not count.
        visible, _ = key.leave_visible(self.start, self.findings, RU, "w1-2")
        after = groups(visible, open_findings(visible, self.findings), RU)
        self.assertEqual([group.pseudonym for group in after][1], "Персона 1")
        self.assertEqual(key.differing(before, after).key, "e1")
        self.assertEqual(key.differing(after, before).key, "w1-2")

    def test_what_is_not_personal_data_is_answered_where_it_was_found_and_only_goes_where_it_was_not(self):
        marked, _ = mark(self.start, (15, 15), "other", RU)
        saved = add_entity(marked, [(4, 4)], "person")
        thrown = key.dismiss(saved, self.findings, [(4, 4), (9, 9), (15, 15)])
        self.assertEqual(thrown.mentions, frozenset())
        self.assertEqual({dismissal.span for dismissal in thrown.dismissals}, {(4, 4), (9, 9)})
        self.assertEqual(self.shown(thrown)[1], ("s2", None, ["s2?"]))
        # Words that are not a span are refused, with nothing dismissed.
        with self.assertRaises(EditError):
            key.dismiss(saved, self.findings, [(4, 4), (4, 99)])

    def test_a_group_is_named_by_the_person_or_by_its_longest_wording_in_base_form(self):
        [orlova, vera, _] = groups(self.start, self.findings, RU)
        self.assertEqual(orlova.wordings, ["Наталья Орлова", "Наталью", "Орлова"])
        self.assertEqual(key.name(orlova, RU), "Наталья Орлова")
        self.assertEqual(key.name(vera, RU), "Вера")
        # None of them in base form: the longest.
        transcript = transcript_of("Про Наталью Орлову и про Орлову.")
        [oblique] = groups(
            Interview(transcript=transcript), [Evidence((2, 3), "person", "t"), Evidence((6, 6), "person", "t")], RU
        )
        self.assertEqual(key.name(oblique, RU), "Наталью Орлову")
        named = rename(add_entity(self.start, [(1, 2)], "person"), 1, "The deputy")
        self.assertEqual(key.name(groups(named, [], RU)[0], RU), "The deputy")
        # Without a dictionary every wording may be a base form.
        formless = languages.Language("xx", same_letters={}, default_pseudonyms=RU.default_pseudonyms)
        self.assertEqual(key.name(groups(Interview(transcript=transcript), [Evidence((2, 3), "person", "t")], formless)[0], formless), "Наталью Орлову")


class LoadingTests(unittest.TestCase):
    def test_a_detector_that_does_not_load_is_reported_as_that(self):
        def load():
            raise OSError("no such file")

        broken = Detector("broken", lambda text: [], load=load)
        language = languages.Language("xx", {}, detectors=(broken,))
        with self.assertRaisesRegex(DetectorsError, "no such file"):
            detect(transcript_of("Hello there"), language)


if __name__ == "__main__":
    unittest.main()
