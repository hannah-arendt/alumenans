"""The interview as anonymized text: what stands in place of the words
that are masked, and in front of a speaker's turns."""

import unittest

from alumenans import languages, rendering
from alumenans.detection import groups
from alumenans.document.interview import (
    Interview,
    Masked,
    Visible,
    add_entity,
    add_mentions,
    name_speaker,
    retext,
    set_decision,
)
from alumenans.document.transcript import from_machine_turns


RU = languages.get("ru")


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


def masks(interview, language=RU):
    return groups.masks(groups.groups(interview, (), language))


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

    def shown(self, interview, language=RU):
        """What stands in place of each masked mention, in the order of the text."""

        shown = rendering.replacements(interview, masks(interview, language), language)
        return [shown[span] for span in sorted(shown)]

    def test_a_pseudonym_takes_the_form_of_the_words_it_replaces_and_keeps_their_punctuation(self):
        self.assertEqual(
            self.shown(self.decided()),
            ["Персоне 1,", "«Организация 2»", "Персона 1", "Организацией 2,", "[возраст].", "Персону 1"],
        )

    def test_a_language_that_gives_no_forms_writes_the_pseudonym_as_it_is(self):
        formless = languages.Language("xx", same_letters={}, default_pseudonyms=RU.default_pseudonyms)
        self.assertEqual(
            self.shown(self.decided(), formless),
            ["Персона 1,", "«Организация 2»", "Персона 1", "Организация 2,", "[возраст].", "Персона 1"],
        )

    def test_what_is_shown_follows_the_decisions_and_the_edits(self):
        interview = self.decided()
        self.assertEqual(len(self.shown(set_decision(interview, 1, Visible()))), 3)
        hidden = set_decision(interview, 4, Masked("Город 1"))
        self.assertEqual(self.shown(hidden)[-1], "Городе 1.")
        edited = retext(interview, 3, "Про Иру говорили в Казани, да.")
        self.assertEqual(self.shown(edited)[-1], "Персону 1")
        # A pseudonym nobody typed is worked out, in the order of the text.
        untyped = add_entity(set_decision(hidden, 4, Masked()), [(2, 2)], "place:city")
        self.assertEqual((self.shown(untyped)[0], self.shown(untyped)[-1]), ("Город 1", "Городе 2."))

    def test_a_speaker_stands_under_the_pseudonym_once_the_name_is_masked(self):
        def label(interview, speaker=2):
            return rendering.speaker_label(interview, speaker, masks(interview), RU)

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
