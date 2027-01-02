"""The proofreading check: two sources of evidence and the policy."""

import unittest
from types import SimpleNamespace

from alumenans import languages
from alumenans.document.editing import retext
from alumenans.document.interview import Dismissal, Hint
from alumenans.document.transcript import from_machine_turns
from alumenans.lexicon import Lexicon, Vocabulary
from alumenans.proofreading import (
    LEXICON,
    POLICY,
    SPEECH_MODEL,
    Evidence,
    check,
    flags,
    not_in_lexicon,
    shown,
    speech_model,
)


RU = languages.get("ru")


# The other wordings of the words of the transcript that `heard` made last,
# by the text of the word. A wording is given as its spelling and its
# probability relative to the written one.
OTHER_WORDINGS: dict[str, tuple] = {}


def other_wordings(word):
    """The other wordings of a word as the speech table would give them:
    each says its text without case and marks, and is spelled when asked."""

    return [
        SimpleNamespace(text=spelling.casefold().replace(".", ""), share=share, spelled=spelling)
        for spelling, share in OTHER_WORDINGS.get(word.text, ())
    ]


def heard(*words):
    """A transcript of one turn. A word is its text, or (text, confidence),
    or (text, confidence, other wordings); the confidence is 0.99 unless
    given."""

    OTHER_WORDINGS.clear()
    entries = []
    for place, word in enumerate(words):
        word = (word,) if isinstance(word, str) else word
        text, confidence, others = (*word, *(0.99, ())[len(word) - 1 :])
        entries.append({"text": text, "start": float(place), "end": place + 0.8, "confidence": confidence})
        OTHER_WORDINGS[text] = others
    return from_machine_turns([{"speaker": 1, "words": entries}])


def flagged(transcript, lexicon=None, dismissals=()):
    """The flags, each as (text, score, sources it rests on, suggestions)."""

    return [
        (view["text"], view["score"], view["reasons"], view["suggestions"])
        for view in (
            shown(flag, transcript)
            for flag in check(transcript, lexicon or Lexicon(RU), dismissals, other_wordings)
        )
    ]


class SourceTests(unittest.TestCase):
    def test_the_speech_model_says_its_doubt_about_every_word_it_wrote(self):
        transcript = heard(("можно", 0.9), ("так", 0.4))
        (turn,) = transcript.turns
        self.assertEqual(
            [(item.span, item.source, round(item.score, 2)) for item in speech_model(turn, Lexicon(RU))],
            [((1, 1), SPEECH_MODEL, 0.1), ((2, 2), SPEECH_MODEL, 0.6)],
        )

    def test_the_speech_model_says_nothing_of_a_word_a_person_typed(self):
        transcript, _ = retext(heard(("мжно", 0.4), "так"), 1, "можно так")
        (turn,) = transcript.turns
        self.assertEqual([item.span for item in speech_model(turn, Lexicon(RU))], [(2, 2)])

    def test_the_lexicon_names_every_word_it_does_not_know(self):
        transcript = heard("Это", "мжно,", "задонатить", "—", "э-э-э")
        (turn,) = transcript.turns
        self.assertEqual(
            [(item.span, item.source, item.score) for item in not_in_lexicon(turn, Lexicon(RU))],
            [((2, 2), LEXICON, 1.0), ((3, 3), LEXICON, 1.0)],
        )
        known = Lexicon(RU, [Vocabulary.of(["задонатить"])])
        self.assertEqual([item.span for item in not_in_lexicon(turn, known)], [(2, 2)])


class PolicyTests(unittest.TestCase):
    def test_a_known_word_is_not_flagged_however_much_the_model_doubted_it(self):
        self.assertEqual(flagged(heard(("можно", 0.73), ("сделать", 0.05))), [])

    def test_an_unknown_word_is_flagged_however_sure_the_model_was(self):
        self.assertEqual(flagged(heard(("мжно", 0.99))), [("мжно", 0.25, [LEXICON], [])])

    def test_an_unknown_word_the_model_doubted_has_the_doubt_as_its_score(self):
        self.assertEqual(
            flagged(heard(("мжно", 0.4))), [("мжно", 0.6, [LEXICON, SPEECH_MODEL], [])]
        )

    def test_a_word_a_person_typed_can_be_unknown_but_not_misheard(self):
        transcript, _ = retext(heard(("можно", 0.3), "так"), 1, "мжно так")
        self.assertEqual(flagged(transcript), [("мжно", 0.25, [LEXICON], [])])
        transcript, _ = retext(heard(("мжно", 0.3), "так"), 1, "можно так")
        self.assertEqual(flagged(transcript), [])

    def test_capitals_and_marks_count_for_nothing(self):
        self.assertEqual(flagged(heard("Можно,", "«Так»", "—", "2020")), [])
        self.assertEqual(flagged(heard("Мжно,")), [("Мжно", 0.25, [LEXICON], [])])

    def test_a_flag_is_the_evidence_of_the_policy_and_rests_on_what_the_sources_said(self):
        (flag,) = check(heard(("мжно", 0.4)), Lexicon(RU))
        self.assertEqual((flag.span, flag.source), ((1, 1), POLICY))
        self.assertEqual(
            [(item.source, round(item.score, 2), item.because) for item in flag.because],
            [(LEXICON, 1.0, ()), (SPEECH_MODEL, 0.6, ())],
        )

    def test_there_is_one_flag_on_a_span_and_the_flags_are_in_the_order_of_the_text(self):
        transcript = heard(("мжно", 0.3), "так", ("сделть", 0.99), ("сделац", 0.2))
        self.assertEqual([text for text, *_ in flagged(transcript)], ["мжно", "сделть", "сделац"])
        self.assertEqual(
            [shown(flag, transcript)["id"] for flag in check(transcript, Lexicon(RU))],
            ["flag-1-1", "flag-3-3", "flag-4-4"],
        )

    def test_a_dismissed_flag_is_left_out(self):
        transcript = heard(("мжно", 0.3), ("тк", 0.3))
        self.assertEqual(
            [text for text, *_ in flagged(transcript, dismissals=[Dismissal((1, 1), Hint.PROOFREADING)])],
            ["тк"],
        )
        # A "no" to personal data on the same word says nothing here.
        self.assertEqual(
            len(flagged(transcript, dismissals=[Dismissal((1, 1), Hint.PERSONAL_DATA)])), 2
        )

    def test_the_policy_works_on_evidence_from_any_source(self):
        transcript = heard("раз", "два", "три")
        words = {word.id: word for word in transcript.words()}
        evidence = [
            Evidence((3, 3), SPEECH_MODEL, 0.5),
            Evidence((3, 3), LEXICON, 1.0),
            Evidence((1, 1), LEXICON, 1.0),
            Evidence((2, 2), SPEECH_MODEL, 0.9),
        ]
        self.assertEqual(
            [(flag.span, flag.score) for flag in flags(evidence, words, Lexicon(RU))],
            [((1, 1), 0.25), ((3, 3), 0.5)],
        )


class SuggestionTests(unittest.TestCase):
    def test_they_are_the_model_s_other_wordings_made_of_known_words_most_probable_first(self):
        word = ("контровать", 0.5, [["контроровать", 0.6], ["контролировать", 0.4], ["катать", 0.2]])
        self.assertEqual(
            flagged(heard(word)),
            [("контровать", 0.5, [LEXICON, SPEECH_MODEL], ["контролировать", "катать"])],
        )

    def test_there_are_at_most_five(self):
        others = [["можно", 0.9], ["мощно", 0.8], ["нужно", 0.7], ["важно", 0.6], ["сложно", 0.5], ["нежно", 0.4]]
        self.assertEqual(
            flagged(heard(("мжно", 0.5, others)))[0][3], ["можно", "мощно", "нужно", "важно", "сложно"]
        )

    def test_it_may_be_several_words_and_keeps_the_model_s_capitals(self):
        word = ("называетсяДождь", 0.9, [["называется Дождь", 0.5]])
        self.assertEqual(flagged(heard(word))[0][3], ["называется Дождь"])

    def test_a_wording_that_the_model_spells_with_a_mark_inside_a_word_is_not_offered(self):
        word = ("мжно", 0.5, [["мож.но", 0.9], ["мощно", 0.8]])
        self.assertEqual(flagged(heard(word))[0][3], ["мощно"])

    def test_a_wording_far_less_probable_than_the_written_one_is_not_offered(self):
        word = ("контровать", 0.5, [["контроровать", 0.6], ["контролировать", 0.009]])
        self.assertEqual(flagged(heard(word))[0][3], [])

    def test_a_wording_that_only_takes_the_hyphens_out_is_not_offered(self):
        word = ("Очень-очень,", 0.9, [["очень очень", 0.8], ["очень точен", 0.3]])
        self.assertEqual(flagged(heard(word)), [("Очень-очень", 0.25, [LEXICON], ["очень точен"])])

    def test_a_word_of_the_study_s_vocabulary_can_be_the_suggestion(self):
        self.assertEqual(flagged(heard(("Морэм", 0.9, [["Марем", 0.3]]))), [("Морэм", 0.25, [LEXICON], [])])
        self.assertEqual(
            flagged(heard(("Морэм", 0.9, [["Марем", 0.3]])), Lexicon(RU, [Vocabulary.of(["Марем"])])),
            [("Морэм", 0.25, [LEXICON], ["Марем"])],
        )

    def test_a_word_a_person_typed_gets_none(self):
        word = ("можно", 0.5, [["мощно", 0.9]])
        transcript, _ = retext(heard(word, "так"), 1, "мжно так")
        self.assertEqual(flagged(transcript), [("мжно", 0.25, [LEXICON], [])])

    def test_in_a_language_without_a_dictionary_no_word_is_flagged_as_unknown(self):
        lexicon = Lexicon(languages.Language("xx", same_letters={}))
        # The same words in a language that has one are all unknown.
        transcript = heard("this", ("is", 0.3), "fine")
        self.assertEqual(len(flagged(transcript)), 3)
        self.assertEqual(flagged(transcript, lexicon), [])


if __name__ == "__main__":
    unittest.main()
