"""Editing a transcript: the edits, free retyping, and what must hold
after any sequence of them."""

import importlib.util
import random
import sys
import unittest

from alumenans.document.editing import (
    EditError,
    align,
    follow_span,
    merge_turns,
    retext,
    set_speaker,
    split_turn,
)
from alumenans.document.transcript import (
    Author,
    from_machine_turns,
    validate,
)
from alumenans.paths import PACKAGE_DIR
from alumenans.text import letters

REPO = PACKAGE_DIR.parents[1]


def machine_turn(speaker, text, start=0.0, step=1.0, length=0.8):
    """A turn as transcription returns it: one word per second, 0.2 s apart."""

    return {
        "speaker": speaker,
        "words": [
            {
                "text": word,
                "start": start + step * index,
                "end": start + step * index + length,
                "confidence": 0.9,
                "alternatives": [["иначе", 0.3]],
            }
            for index, word in enumerate(text.split())
        ],
    }


def one_turn(text, **timing):
    return from_machine_turns([machine_turn(1, text, **timing)])


def described(transcript, turn_index=0):
    """A turn's words as (id, text, start, end), times rounded."""

    return [
        (word.id, word.text, round(word.start, 3), round(word.end, 3))
        for word in transcript.turns[turn_index].words
    ]


class WordRulesTests(unittest.TestCase):
    """What retyping does to the words, when a run of n words becomes m."""

    def test_a_change_of_punctuation_or_case_keeps_everything(self):
        before = one_turn("привет как дела")
        after, replaced = retext(before, 1, "Привет, как дела")
        validate(after)
        word = after.turns[0].words[0]
        self.assertEqual((word.id, word.text, word.start, word.end), (1, "Привет,", 0.0, 0.8))
        self.assertEqual(word.confidence, 0.9)
        self.assertEqual(word.alternatives, (("иначе", 0.3),))
        self.assertEqual(word.author, Author.SPEECH_MODEL)
        self.assertEqual(replaced, {})

    def test_retyped_letters_keep_the_word_and_its_time_but_not_what_the_model_said_of_it(self):
        before = one_turn("по Морем гуляли")
        after, replaced = retext(before, 1, "по Марем гуляли")
        validate(after)
        word = after.turns[0].words[1]
        self.assertEqual((word.id, word.text, word.start, word.end), (2, "Марем", 1.0, 1.8))
        self.assertIsNone(word.confidence)
        self.assertEqual(word.alternatives, ())
        self.assertEqual(word.author, Author.HUMAN)
        self.assertEqual(word.origin, (2,))
        self.assertEqual(replaced, {})

    def test_one_word_split_in_two_shares_its_time_by_letters(self):
        before = one_turn("ну вобщем да", length=0.6)
        after, replaced = retext(before, 1, "ну в общем да")
        validate(after)
        self.assertEqual(
            described(after),
            [(1, "ну", 0.0, 0.6), (4, "в", 1.0, 1.1), (5, "общем", 1.1, 1.6), (3, "да", 2.0, 2.6)],
        )
        for word in after.turns[0].words[1:3]:
            self.assertEqual(word.origin, (2,))
            self.assertIsNone(word.confidence)
            self.assertEqual(word.author, Author.HUMAN)
        self.assertEqual(replaced, {2: (4, 5)})

    def test_two_words_joined_take_the_time_of_both(self):
        after, replaced = retext(one_turn("а по этому да"), 1, "а поэтому да")
        validate(after)
        self.assertEqual(described(after)[1], (5, "поэтому", 1.0, 2.8))
        self.assertEqual(after.turns[0].words[1].origin, (2, 3))
        self.assertEqual(replaced, {2: (5,), 3: (5,)})

    def test_two_words_become_three(self):
        # The old words and the new ones have no letters in common, so they
        # are replaced together.
        after, replaced = retext(one_turn("раз кот пёс"), 1, "раз мяч жир луг")
        validate(after)
        self.assertEqual(
            described(after),
            [(1, "раз", 0.0, 0.8), (4, "мяч", 1.0, 1.6), (5, "жир", 1.6, 2.2), (6, "луг", 2.2, 2.8)],
        )
        self.assertEqual(replaced, {2: (4, 5, 6), 3: (4, 5, 6)})

    def test_deleted_words_leave_a_gap_and_the_neighbours_alone(self):
        before = one_turn("раз два три четыре")
        after, replaced = retext(before, 1, "раз четыре")
        validate(after)
        self.assertEqual(described(after), [(1, "раз", 0.0, 0.8), (4, "четыре", 3.0, 3.8)])
        self.assertIs(after.turns[0].words[0], before.turns[0].words[0])
        self.assertEqual(replaced, {2: (), 3: ()})

    def test_a_typed_word_takes_the_silence_between_its_neighbours(self):
        after, replaced = retext(one_turn("раз три"), 1, "раз два три")
        validate(after)
        self.assertEqual(
            described(after), [(1, "раз", 0.0, 0.8), (3, "два", 0.8, 1.0), (2, "три", 1.0, 1.8)]
        )
        word = after.turns[0].words[1]
        self.assertEqual((word.origin, word.confidence, word.author), ((), None, Author.HUMAN))
        self.assertEqual(replaced, {})

    def test_without_silence_the_word_before_shares_its_time(self):
        before = one_turn("раз три", step=1.0, length=1.0)
        after, _ = retext(before, 1, "раз два три")
        validate(after)
        self.assertEqual(
            described(after), [(1, "раз", 0.0, 0.5), (3, "два", 0.5, 1.0), (2, "три", 1.0, 2.0)]
        )
        self.assertIs(after.turns[0].words[2], before.turns[0].words[1])

    def test_at_the_start_of_a_turn_the_word_after_shares_its_time(self):
        after, _ = retext(one_turn("три четыре", start=4.0), 1, "два три четыре")
        validate(after)
        self.assertEqual(described(after)[:2], [(3, "два", 4.0, 4.4), (1, "три", 4.4, 4.8)])

    def test_at_the_end_of_a_turn_the_last_word_shares_its_time(self):
        after, _ = retext(one_turn("раз два"), 1, "раз два три")
        validate(after)
        self.assertEqual(described(after)[1:], [(2, "два", 1.0, 1.4), (3, "три", 1.4, 1.8)])

    def test_a_typed_dash_takes_no_time(self):
        after, _ = retext(one_turn("да нет", length=1.0), 1, "да — нет")
        validate(after)
        self.assertEqual(
            described(after), [(1, "да", 0.0, 1.0), (3, "—", 1.0, 1.0), (2, "нет", 1.0, 2.0)]
        )

    def test_new_words_never_start_after_the_word_that_follows(self):
        # The speech model sometimes lets a word end after the next began.
        before = from_machine_turns(
            [
                {
                    "speaker": 1,
                    "words": [
                        {"text": "поэтому", "start": 1.0, "end": 3.0},
                        {"text": "да", "start": 2.0, "end": 2.5},
                    ],
                }
            ]
        )
        after, _ = retext(before, 1, "по этому да")
        validate(after)
        self.assertLessEqual(after.turns[0].words[1].start, 2.0)


class TurnEditTests(unittest.TestCase):
    def two_turns(self):
        return from_machine_turns(
            [machine_turn(1, "раз два три"), machine_turn(2, "четыре пять", start=10.0)]
        )

    def test_a_split_gives_the_second_part_a_new_identifier(self):
        before = self.two_turns()
        after, replaced = split_turn(before, 1, 1)
        validate(after)
        self.assertEqual(
            [(turn.id, turn.speaker, turn.text) for turn in after.turns],
            [(1, 1, "раз"), (3, 1, "два три"), (2, 2, "четыре пять")],
        )
        self.assertEqual(replaced, {})
        self.assertIs(after.turns[2], before.turns[1])
        self.assertEqual(after.next_turn_id, 4)
        for word_before, word_after in zip(before.words(), after.words()):
            self.assertIs(word_after, word_before)

    def test_a_split_at_either_end_is_refused(self):
        for at in (0, 3, -1):
            with self.assertRaises(EditError):
                split_turn(self.two_turns(), 1, at)

    def test_a_merge_keeps_the_first_turn(self):
        one_speaker, _ = set_speaker(self.two_turns(), 2, 1)
        after, _ = merge_turns(one_speaker, 1)
        validate(after)
        self.assertEqual(
            [(turn.id, turn.speaker, turn.text) for turn in after.turns],
            [(1, 1, "раз два три четыре пять")],
        )

    def test_turns_by_different_speakers_are_not_merged(self):
        with self.assertRaisesRegex(EditError, "different speakers"):
            merge_turns(self.two_turns(), 1)

    def test_split_then_merge_gives_the_same_words_back(self):
        before = self.two_turns()
        split, _ = split_turn(before, 1, 2)
        merged, _ = merge_turns(split, 1)
        self.assertEqual(merged.turns, before.turns)

    def test_the_last_turn_has_nothing_to_merge_with(self):
        with self.assertRaises(EditError):
            merge_turns(self.two_turns(), 2)

    def test_the_speaker_of_a_turn_can_be_changed(self):
        before = self.two_turns()
        after, _ = set_speaker(before, 2, 1)
        validate(after)
        self.assertEqual([turn.speaker for turn in after.turns], [1, 1])
        self.assertIs(after.turns[1].words, before.turns[1].words)
        same, _ = set_speaker(before, 2, 2)
        self.assertIs(same, before)

    def test_a_selection_goes_to_the_other_speaker(self):
        # Split before it, split after it, change the speaker of the middle.
        transcript = self.two_turns()
        transcript, _ = split_turn(transcript, 1, 1)
        middle = transcript.turns[1].id
        transcript, _ = split_turn(transcript, middle, 1)
        transcript, _ = set_speaker(transcript, middle, 2)
        validate(transcript)
        self.assertEqual(
            [(turn.speaker, turn.text) for turn in transcript.turns],
            [(1, "раз"), (2, "два"), (1, "три"), (2, "четыре пять")],
        )

    def overlapping(self):
        # Speaker 2 puts in one word while speaker 1 is still talking.
        return from_machine_turns(
            [machine_turn(1, "раз два три четыре"), machine_turn(2, "мгм", start=1.5, length=0.3)]
        )

    def test_a_split_of_an_overlapped_turn_puts_the_parts_in_order_of_start(self):
        after, _ = split_turn(self.overlapping(), 1, 2)
        validate(after)
        self.assertEqual([turn.text for turn in after.turns], ["раз два", "мгм", "три четыре"])

    def test_deleting_the_start_of_an_overlapped_turn_can_move_it(self):
        after, _ = retext(self.overlapping(), 1, "три четыре")
        validate(after)
        self.assertEqual([turn.text for turn in after.turns], ["мгм", "три четыре"])

    def test_overlapping_turns_are_not_merged(self):
        with self.assertRaises(EditError):
            merge_turns(self.overlapping(), 1)

    def test_an_unknown_turn_is_refused(self):
        for edit, arguments in ((retext, ("а",)), (split_turn, (1,)), (merge_turns, ()), (set_speaker, (1,))):
            with self.subTest(edit=edit.__name__):
                with self.assertRaises(EditError):
                    edit(self.two_turns(), 9, *arguments)


class AlignTests(unittest.TestCase):
    def runs(self, old, new):
        return align(old.split(), new.split())

    def test_the_same_text_needs_nothing(self):
        self.assertEqual(self.runs("раз два три", "раз два три"), [])
        self.assertEqual(self.runs("", ""), [])

    def test_one_changed_word(self):
        self.assertEqual(self.runs("по Морем гуляли", "по Марем гуляли"), [(1, 1, ("Марем",))])

    def test_a_typed_and_a_deleted_word(self):
        self.assertEqual(self.runs("раз три", "раз два три"), [(1, 0, ("два",))])
        self.assertEqual(self.runs("раз два три", "раз три"), [(1, 1, ())])
        self.assertEqual(self.runs("раз", "раз два"), [(1, 0, ("два",))])
        self.assertEqual(self.runs("три", "два три"), [(0, 0, ("два",))])
        self.assertEqual(self.runs("раз", ""), [(0, 1, ())])

    def test_a_repeated_word_loses_one_copy(self):
        self.assertEqual(self.runs("да да да", "да да"), [(2, 1, ())])

    def test_a_split_next_to_a_join_is_seen_as_two_changes(self):
        self.assertEqual(
            self.runs("Я ходил вобщем по этому поводу", "Я ходил, в общем, поэтому поводу"),
            [(1, 1, ("ходил,",)), (2, 1, ("в", "общем,")), (3, 2, ("поэтому",))],
        )

    def test_punctuation_and_case_do_not_make_a_word_another_word(self):
        self.assertEqual(self.runs("привет как дела", "Привет, как дела?"), [(0, 1, ("Привет,",)), (2, 1, ("дела?",))])
        # A word typed at the end of a sentence takes the mark with it: the
        # word in front of it is still the same word.
        self.assertEqual(
            self.runs("можно очень? да", "можно очень коротко? да"),
            [(1, 1, ("очень",)), (2, 0, ("коротко?",))],
        )
        self.assertEqual(self.runs("да — нет", "да... нет"), [(0, 1, ("да...",)), (1, 1, ())])

    def test_no_new_word_in_a_replaced_stretch_comes_from_nothing(self):
        # "Мария" has too few of the letters of "Мариванна" to be a retyping
        # of it, but it is not a word typed in front of it either.
        self.assertEqual(
            self.runs("звонила Мариванна вчера", "звонила Мария Ивановна вчера"),
            [(1, 1, ("Мария", "Ивановна"))],
        )
        self.assertEqual(
            self.runs("звонила Мариванна пришла", "звонила Мария Ивановна ушла"),
            [(1, 1, ("Мария", "Ивановна")), (2, 1, ("ушла",))],
        )
        # After the first piece, such a word joins the piece before it.
        self.assertEqual(
            self.runs("звонила Мариванна вчера", "звонила Ивановна Маша вчера"),
            [(1, 1, ("Ивановна", "Маша"))],
        )
        self.assertEqual(
            self.runs("alot into", "a lot very in to"),
            [(0, 1, ("a", "lot", "very")), (1, 1, ("in", "to"))],
        )

    def test_words_with_nothing_in_common_are_replaced_together(self):
        self.assertEqual(self.runs("раз кот пёс три", "раз жук три"), [(1, 2, ("жук",))])

    def test_changes_in_two_places_are_two_runs(self):
        self.assertEqual(
            self.runs("раз два три четыре пять", "раз две три четыре шесть семь"),
            [(1, 1, ("две",)), (4, 1, ("шесть", "семь"))],
        )

    def test_the_runs_always_rebuild_the_new_text(self):
        rng = random.Random(7)
        vocabulary = "да нет вот в общем по этому поэтому вобщем — ну, так. Марем".split()
        for _ in range(500):
            old = [rng.choice(vocabulary) for _ in range(rng.randint(0, 8))]
            new = [rng.choice(vocabulary) for _ in range(rng.randint(0, 8))]
            rebuilt = list(old)
            position = 0
            for first, count, texts in reversed(align(old, new)):
                rebuilt[first : first + count] = texts
            for first, count, _ in align(old, new):
                self.assertGreaterEqual(first, position)
                position = first + count
            self.assertEqual(rebuilt, new, (old, new))


class RetextTests(unittest.TestCase):
    def test_the_example_from_the_design(self):
        before = one_turn("Я ходил вобщем по этому поводу", length=0.6)
        after, replaced = retext(before, 1, "Я ходил, в общем, поэтому поводу")
        validate(after)
        words = after.turns[0].words
        self.assertEqual(after.turns[0].text, "Я ходил, в общем, поэтому поводу")
        # Untouched, and punctuation only: the same words.
        self.assertIs(words[0], before.turns[0].words[0])
        self.assertEqual((words[1].id, words[1].confidence), (2, 0.9))
        self.assertIs(words[5], before.turns[0].words[5])
        # One word became two.
        self.assertEqual([word.origin for word in words[2:4]], [(3,), (3,)])
        self.assertEqual((words[2].start, words[3].end), (2.0, 2.6))
        self.assertAlmostEqual(words[2].end, 2.1)
        # Two became one.
        self.assertEqual((words[4].origin, words[4].start, words[4].end), ((4, 5), 3.0, 4.6))
        self.assertEqual(replaced[3], (words[2].id, words[3].id))
        self.assertEqual(replaced[4], (words[4].id,))
        self.assertEqual(replaced[5], (words[4].id,))

    def test_the_turns_own_text_changes_nothing(self):
        before = one_turn("Привет, как дела?")
        after, replaced = retext(before, 1, before.turns[0].text)
        self.assertIs(after, before)
        self.assertEqual(replaced, {})

    def test_whitespace_is_not_content(self):
        before = one_turn("Привет, как дела?")
        after, _ = retext(before, 1, "  Привет,\n как\t дела?  ")
        self.assertIs(after, before)

    def test_empty_text_removes_the_turn(self):
        before = from_machine_turns([machine_turn(1, "да"), machine_turn(2, "нет", start=5.0)])
        after, replaced = retext(before, 2, "   ")
        validate(after)
        self.assertEqual([turn.id for turn in after.turns], [1])
        self.assertEqual(replaced, {2: ()})

    def test_other_turns_are_the_same_objects(self):
        before = from_machine_turns([machine_turn(1, "да"), machine_turn(2, "нет", start=5.0)])
        after, _ = retext(before, 2, "нет, конечно")
        self.assertIs(after.turns[0], before.turns[0])

    def test_editing_a_computed_time_again_stays_inside_it(self):
        machine = one_turn("ну вобщем да", length=0.6)
        once, _ = retext(machine, 1, "ну в общем да")
        twice, _ = retext(once, 1, "ну в об щем да")
        validate(twice)
        words = twice.turns[0].words
        self.assertEqual((words[1].start, words[3].end), (1.0, 1.6))
        self.assertIs(words[0], machine.turns[0].words[0])
        self.assertIs(words[4], machine.turns[0].words[2])
        self.assertEqual({word.origin for word in words[1:4]}, {(2,)})

    def test_an_unknown_turn_is_refused(self):
        with self.assertRaises(EditError):
            retext(one_turn("да"), 9, "нет")


# ---------------------------------------------------------------------------
# Any sequence of edits
# ---------------------------------------------------------------------------

VOCABULARY = (
    "да нет вот ну, так. в общем, поэтому по этому Марем Морем — «тема» "
    "что-то Қазақстанда э-э-э привет, а? 2024 [смеётся]"
).split()


def random_transcript(rng):
    turns = []
    clock = 0.0
    for _ in range(rng.randint(2, 7)):
        words = []
        start = clock
        for _ in range(rng.randint(1, 10)):
            length = rng.choice((0.1, 0.3, 0.6))
            words.append(
                {
                    "text": rng.choice(VOCABULARY),
                    "start": clock,
                    "end": clock + length,
                    "confidence": rng.random(),
                }
            )
            # Words back to back, with a short gap, or after a real pause.
            clock += length + rng.choice((0.0, 0.0, 0.05, 0.4))
        turns.append({"speaker": rng.randint(1, 2), "words": words})
        if rng.random() < 0.2:
            # The next turn starts while this one is still going.
            clock = (start + clock) / 2
    return from_machine_turns(turns)


def scrambled(rng, text):
    """A turn's text after a person had their way with it."""

    words = text.split()
    for _ in range(rng.randint(1, 3)):
        action = rng.choice(("retype", "insert", "delete", "join", "split", "punctuate"))
        at = rng.randrange(len(words)) if words else 0
        if action == "insert" or not words:
            words.insert(at, rng.choice(VOCABULARY))
        elif action == "retype":
            words[at] = rng.choice(VOCABULARY)
        elif action == "delete":
            del words[at]
        elif action == "join" and at + 1 < len(words):
            words[at : at + 2] = [words[at] + words[at + 1]]
        elif action == "split" and len(words[at]) > 1:
            cut = rng.randrange(1, len(words[at]))
            words[at : at + 1] = [words[at][:cut], words[at][cut:]]
        elif action == "punctuate":
            words[at] = words[at] + rng.choice(",.!")
    return (" " * rng.randint(0, 2)).join([""] + words) if rng.random() < 0.1 else " ".join(words)


class AnySequenceOfEditsTests(unittest.TestCase):
    """Thousands of random edits. After each one the transcript must still
    be sound, and the edit must have been honest about what it touched."""

    def check_step(self, before, after, replaced):
        validate(after)
        if after is before:
            self.assertEqual(replaced, {})
            return
        old = {word.id: word for word in before.words()}
        new = {word.id: word for word in after.words()}

        # Identifiers are never reused, and every lost word is accounted for.
        for word_id in new.keys() - old.keys():
            self.assertGreaterEqual(word_id, before.next_word_id)
        self.assertEqual(old.keys() - new.keys(), replaced.keys())
        for successors in replaced.values():
            self.assertLessEqual(set(successors), new.keys() - old.keys())

        # A word that stayed and was not retyped still says the same thing.
        for word_id in old.keys() & new.keys():
            if letters(new[word_id].text) != letters(old[word_id].text):
                self.assertIsNone(new[word_id].confidence)
                self.assertEqual(new[word_id].alternatives, ())
            else:
                self.assertEqual(new[word_id].confidence, old[word_id].confidence)
                self.assertEqual(new[word_id].alternatives, old[word_id].alternatives)
                self.assertEqual(new[word_id].origin, old[word_id].origin)

        # New words that replaced old ones are heard inside the old ones' time.
        for word_id, successors in replaced.items():
            lost = [other for other, same in replaced.items() if same == successors]
            earliest = min(old[other].start for other in lost)
            latest = max(old[other].end for other in lost)
            for successor in successors:
                self.assertGreaterEqual(new[successor].start, earliest)
                self.assertLessEqual(new[successor].end, latest)
                self.assertEqual(
                    set(new[successor].origin),
                    {source for other in lost for source in old[other].origin},
                )

    def check_only_one_turn_touched(self, before, after, turn_id):
        for turn in before.turns:
            if turn.id != turn_id:
                self.assertIs(after.turn(turn.id), turn)

    def check_runs_are_local(self, before, after, turn_id, runs):
        """Words outside the replaced runs are the same objects, except one
        neighbour for each run that only inserts: it shares its time with
        the new words."""

        if turn_id not in after.turn_indexes:
            return
        new_words = iter(after.turn(turn_id).words)
        kept = []
        done = 0
        for first, count, texts in runs:
            kept += [(old, next(new_words)) for old in before.turn(turn_id).words[done:first]]
            for _ in texts:
                next(new_words)
            done = first + count
        kept += [(old, next(new_words)) for old in before.turn(turn_id).words[done:]]
        moved = 0
        for old, now in kept:
            self.assertEqual((now.id, now.text), (old.id, old.text))
            if now is not old:
                moved += 1
                self.assertGreaterEqual(now.start, old.start)
                self.assertLessEqual(now.end, old.end)
        self.assertLessEqual(moved, sum(1 for _, count, _ in runs if count == 0))

    def test_random_edits_keep_the_transcript_sound(self):
        for seed in range(40):
            rng = random.Random(seed)
            transcript = random_transcript(rng)
            validate(transcript)
            for step in range(120):
                if not transcript.turns:
                    break
                turn = rng.choice(transcript.turns)
                kind = rng.choice(("retext", "retext", "retext", "retext", "split", "merge", "speaker"))
                with self.subTest(seed=seed, step=step, kind=kind):
                    before = transcript
                    if kind == "retext":
                        text = scrambled(rng, turn.text)
                        transcript, replaced = retext(before, turn.id, text)
                        runs = align([word.text for word in turn.words], text.split())
                        self.check_runs_are_local(before, transcript, turn.id, runs)
                        if text.split():
                            self.assertEqual(transcript.turn(turn.id).text, " ".join(text.split()))
                        else:
                            self.assertNotIn(turn.id, transcript.turn_indexes)
                        self.check_only_one_turn_touched(before, transcript, turn.id)
                    elif kind == "split":
                        if len(turn.words) < 2:
                            continue
                        at = rng.randint(1, len(turn.words) - 1)
                        transcript, replaced = split_turn(before, turn.id, at)
                        self.assertEqual(len(transcript.turns), len(before.turns) + 1)
                    elif kind == "merge":
                        index = before.turn_indexes[turn.id]
                        if index + 1 == len(before.turns):
                            continue
                        following = before.turns[index + 1]
                        try:
                            transcript, replaced = merge_turns(before, turn.id)
                        except EditError:
                            self.assertTrue(
                                following.speaker != turn.speaker
                                or following.words[0].start < turn.words[-1].start
                            )
                            continue
                        self.assertEqual(
                            transcript.turn(turn.id).words, turn.words + following.words
                        )
                    else:
                        transcript, replaced = set_speaker(before, turn.id, rng.randint(1, 3))
                    if kind in ("split", "merge", "speaker"):
                        self.assertEqual(replaced, {})
                        self.assertEqual(
                            {word.id: word for word in transcript.words()},
                            {word.id: word for word in before.words()},
                        )
                    self.check_step(before, transcript, replaced)
                    # Re-entering any turn's own text changes nothing.
                    if transcript.turns:
                        probe = rng.choice(transcript.turns)
                        self.assertIs(retext(transcript, probe.id, probe.text)[0], transcript)


class FollowSpanTests(unittest.TestCase):
    def test_an_untouched_span_stays(self):
        before = one_turn("раз два три четыре")
        after, replaced = retext(before, 1, "раз два три пять")
        self.assertEqual(follow_span(before, after, replaced, (1, 2)), [(1, 2)])

    def test_a_span_follows_its_words_into_what_replaced_them(self):
        before = one_turn("звонил Иван Петров вчера")
        after, replaced = retext(before, 1, "звонил Иван Пет ров вчера")
        [span] = follow_span(before, after, replaced, (2, 3))
        self.assertEqual([after.word(word_id).text for word_id in span], ["Иван", "ров"])

    def test_a_span_shrinks_when_one_end_is_deleted(self):
        before = one_turn("звонил Иван Петров вчера")
        after, replaced = retext(before, 1, "звонил Иван вчера")
        self.assertEqual(follow_span(before, after, replaced, (2, 3)), [(2, 2)])

    def test_a_span_whose_words_are_all_deleted_is_gone(self):
        before = one_turn("звонил Иван Петров вчера")
        after, replaced = retext(before, 1, "звонил вчера")
        self.assertEqual(follow_span(before, after, replaced, (2, 3)), [])

    def test_retyped_words_stay_in_place(self):
        before = one_turn("по Морем гуляли")
        after, replaced = retext(before, 1, "по Марем гуляли")
        self.assertEqual(replaced, {})
        self.assertEqual(follow_span(before, after, replaced, (2, 2)), [(2, 2)])

    def test_a_turn_split_inside_a_span_cuts_it_in_two(self):
        before = one_turn("звонил Иван Петров вчера")
        after, replaced = split_turn(before, 1, 2)
        self.assertEqual(follow_span(before, after, replaced, (2, 3)), [(2, 2), (3, 3)])


# ---------------------------------------------------------------------------
# Real recordings
# ---------------------------------------------------------------------------


def corpus_tool():
    name = "corpus_tool"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, REPO / "tools" / "corpus.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def proofread_whole(corpus, case):
    """The machine transcript of a case as one turn, and that turn retyped
    into the text a person wrote for the same recording.

    One turn, because the person's turns are not cut where the machine's
    are; the words and their times are what is being checked."""

    machine_turns = corpus.accepted_transcript(case)["turns"]
    words = [word for turn in machine_turns for word in turn.get("words") or ()]
    machine = from_machine_turns([{"speaker": 1, "words": words}])
    reference, _ = corpus.parse_marked_reference(case.reference_path.read_text(encoding="utf-8"), case.pack)
    text = " ".join(turn.text for turn in reference.turns)
    proofread, replaced = retext(machine, 1, text)
    return machine, proofread, replaced, text


class RealRecordingTests(unittest.TestCase):
    """Proofreading a real machine transcript in one go, on the recordings
    in tests/corpus. Skipped where there are none, such as in CI today."""

    def test_proofreading_keeps_the_time_of_the_words_it_leaves_alone(self):
        corpus = corpus_tool()
        cases = [case for case in corpus.discover() if case.reference_path.is_file()]
        if not cases:
            self.skipTest("no recordings with a reference in tests/corpus")
        for case in cases:
            with self.subTest(case=case.name):
                try:
                    machine, proofread, replaced, text = proofread_whole(corpus, case)
                except corpus.StageUnavailable as reason:
                    self.skipTest(str(reason))
                validate(proofread)
                words = proofread.turns[0].words
                self.assertEqual(proofread.turns[0].text, " ".join(text.split()))

                # A word that is still there is heard where the machine heard
                # it. Its time can only have shrunk, to make room for a word
                # typed next to it.
                kept = [word for word in words if word.id in machine.positions]
                for word in kept:
                    heard = machine.word(word.id)
                    self.assertGreaterEqual(word.start, heard.start, word)
                    self.assertLessEqual(word.end, heard.end, word)
                # A proofread transcript is mostly the machine's own words,
                # with the machine's own times.
                measured = [
                    word
                    for word in kept
                    if (word.start, word.end)
                    == (machine.word(word.id).start, machine.word(word.id).end)
                ]
                self.assertGreater(len(measured), len(words) / 2)
                # Whatever was replaced is heard where its source was.
                for word in words:
                    if word.id in machine.positions or not word.origin:
                        continue
                    sources = [machine.word(source) for source in word.origin]
                    self.assertGreaterEqual(word.start, min(source.start for source in sources))
                    self.assertLessEqual(word.end, max(source.end for source in sources))


if __name__ == "__main__":
    unittest.main()
