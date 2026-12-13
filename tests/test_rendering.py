"""The interview as text: plain and anonymized, for the file and the
export, and the key that undoes the anonymization."""

import unittest

from alumenans import i18n, languages, rendering
from alumenans.document.interview import (
    Interview,
    Masked,
    Visible,
    add_entity,
    add_mentions,
    join_entities,
    name_speaker,
    retext,
    set_decision,
    set_topic,
)
from alumenans.document.transcript import from_machine_turns


RU = languages.get("ru")


def setUpModule():
    i18n.set_language("ru", persist=False)


def interview_of(*texts):
    """One turn per text, ten seconds each, the speakers alternating.
    Words are numbered from 1 through the turns."""

    return Interview(
        transcript=from_machine_turns(
            [
                {
                    "speaker": index % 2 + 1,
                    "words": [{"text": text, "start": 10 * index, "end": 10 * index + 9}],
                }
                for index, text in enumerate(texts)
            ]
        )
    )


class RenderingTests(unittest.TestCase):
    def decided(self):
        """Words: 4-5 and 9-10 and 18 name a person, 7 and 13 an
        organization, 14-16 are an age, 21 is a town that stays visible."""

        interview = interview_of(
            "Вчера я звонила Ирине Михайловой, а «Ромашка» молчит.",
            "Ирина Михайлова работает с Ромашкой, ей 40 лет.",
            "Про Ирину говорили в Казани.",
        )
        interview = add_entity(interview, [(4, 5), (9, 10), (18, 18)], "person", Masked("Персона 1"))
        interview = add_entity(interview, [(7, 7), (13, 13)], "org", Masked("Организация 2"))
        interview = add_entity(interview, [(14, 16)], "age", Masked("[возраст]"))
        return add_entity(interview, [(21, 21)], "place:city", Visible())

    def texts(self, interview, language=RU):
        return [turn["text"] for turn in rendering.turns_for_export(interview, language)]

    def test_a_language_that_gives_no_forms_writes_the_pseudonym_as_it_is(self):
        formless = languages.Language("xx", same_letters={}, default_pseudonyms=RU.default_pseudonyms)
        self.assertEqual(
            self.texts(self.decided(), formless),
            [
                "Вчера я звонила Персона 1, а «Организация 2» молчит.",
                "Персона 1 работает с Организация 2, [возраст].",
                "Про Персона 1 говорили в Казани.",
            ],
        )

    def test_the_text_follows_the_decisions_and_the_edits(self):
        interview = self.decided()
        visible = set_decision(interview, 1, Visible())
        self.assertEqual(self.texts(visible)[2], "Про Ирину говорили в Казани.")
        hidden = set_decision(interview, 4, Masked("Город 1"))
        self.assertEqual(self.texts(hidden)[2], "Про Персону 1 говорили в Городе 1.")
        # A pseudonym nobody typed is worked out, in the order of the text.
        untyped = add_entity(set_decision(hidden, 4, Masked()), [(2, 2)], "place:city")
        self.assertEqual(
            self.texts(untyped),
            [
                "Вчера Город 1 звонила Персоне 1, а «Организация 2» молчит.",
                "Персона 1 работает с Организацией 2, [возраст].",
                "Про Персону 1 говорили в Городе 2.",
            ],
        )
        edited = retext(interview, 3, "Про Иру говорили в Казани, да.")
        self.assertEqual(self.texts(edited)[2], "Про Персону 1 говорили в Казани, да.")

    def test_the_export_holds_each_turn_with_its_place_and_time(self):
        [first, second, third] = rendering.turns_for_export(self.decided(), RU)
        self.assertEqual(
            {key: value for key, value in second.items() if key != "text"},
            {"id": 2, "ordinal": 1, "speaker": 2, "start": 10.0, "end": 19.0},
        )

    def test_the_file_has_a_paragraph_per_speaker_and_a_time_where_a_topic_begins(self):
        interview = interview_of("Здравствуйте.", "Добрый день.", "Я Ирина.", "Очень приятно.")
        one_speaker = interview_of("Раз.", "Два.")
        self.assertEqual(
            rendering.transcript_text(one_speaker, False, RU), "Спикер 1: Раз.\n\nСпикер 2: Два."
        )

        interview = add_entity(interview, [(5, 5)], "person", Masked("Персона 1"))
        interview = add_entity(name_speaker(interview, 2, "Анна"), [], "person", Masked("Респондент"), [2])
        interview = set_topic(interview, 3, "About her")
        self.assertEqual(
            rendering.transcript_text(interview, True, RU),
            "Спикер 1: Здравствуйте.\n\nРеспондент: Добрый день.\n\n"
            "[00:20]\n\nСпикер 1: Я Персона 1.\n\nРеспондент: Очень приятно.",
        )
        self.assertIn("Спикер 1: Я Ирина.", rendering.transcript_text(interview, False, RU))

    def test_turns_by_one_speaker_in_a_row_are_one_paragraph_unless_a_topic_begins(self):
        transcript = from_machine_turns(
            [
                {"speaker": 1, "words": [{"text": text, "start": 10 * index, "end": 10 * index + 9}]}
                for index, text in enumerate(["Раз.", "Два.", "Три."])
            ]
        )
        interview = Interview(transcript=transcript)
        self.assertEqual(rendering.transcript_text(interview, False, RU), "Спикер 1: Раз. Два. Три.")
        self.assertEqual(
            rendering.transcript_text(set_topic(interview, 3, ""), False, RU),
            "Спикер 1: Раз. Два.\n\n[00:20]\n\nСпикер 1: Три.",
        )

    def test_the_key_lists_each_pseudonym_with_the_wordings_it_replaced(self):
        interview = self.decided()
        self.assertEqual(
            rendering.key(interview, RU),
            [
                ("Персона 1", ["Ирине Михайловой", "Ирина Михайлова", "Ирину"]),
                ("Организация 2", ["Ромашка", "Ромашкой"]),
                ("[возраст]", ["ей 40 лет"]),
            ],
        )
        text = rendering.key_text(interview, RU)
        self.assertIn("\n1\tПерсона 1\tИрине Михайловой | Ирина Михайлова | Ирину\n", text)
        self.assertTrue(text.endswith("3\t[возраст]\tей 40 лет"))
        self.assertIn("\n\n№\tЗамена\tИсходные формы\n1\t", text)
        # What is said to the researcher follows the interface language.
        self.addCleanup(i18n.set_language, "ru", persist=False)
        i18n.set_language("en", persist=False)
        english = rendering.key_text(interview, RU)
        self.assertTrue(english.startswith("WARNING: this file restores"))
        self.assertIn("№\tReplacement\tOriginal wordings\n1\tПерсона 1\t", english)
        # A speaker's name is one of the wordings of the entity it is.
        named = name_speaker(interview, 2, "Ирина Михайлова")
        self.assertEqual(rendering.key(named, RU), rendering.key(interview, RU))
        named = add_entity(named, [], "person", Masked("Персона 9"), speakers=[2])
        self.assertEqual(rendering.key(named, RU)[0], ("Персона 9", ["Ирина Михайлова"]))
        self.assertEqual(rendering.key(join_entities(named, 5, 1), RU)[0][1][0], "Ирина Михайлова")
        # Two entities given one pseudonym are one line of the key.
        same = set_decision(interview, 2, Masked("Персона 1"))
        self.assertEqual(len(rendering.key(same, RU)), 2)

    def test_a_speaker_stands_under_the_pseudonym_once_the_name_is_masked(self):
        def label(interview, speaker=2):
            return rendering.speaker_label(interview, speaker, rendering.masks(interview, RU), RU)

        named = name_speaker(self.decided(), 2, "Ирина Михайлова")
        self.assertEqual(label(named), "Ирина Михайлова")
        self.assertEqual(label(named, 1), "Спикер 1")
        self.assertEqual(label(add_mentions(named, [], 1, speakers=[2])), "Персона 1")
        own = add_entity(named, [], "person", speakers=[2])
        # The number that another entity has is skipped.
        self.assertEqual(label(own), "Персона 2")
        self.assertEqual(label(set_decision(own, 5, Visible())), "Ирина Михайлова")


if __name__ == "__main__":
    unittest.main()
