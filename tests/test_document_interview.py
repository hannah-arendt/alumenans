"""The interview value: what a person decided, how it follows edits of the
text, and what must hold after any sequence of actions."""

import random
import unittest
from dataclasses import replace

from alumenans.document import editing
from alumenans.document.editing import EditError, MergeTurns, ReplaceWords, SetSpeaker, SplitTurn
from alumenans.document.interview import (
    PERSONAL_DATA,
    PROOFREADING,
    Dismissal,
    Entity,
    Interview,
    InvalidInterview,
    Mention,
    SpeakerName,
    add_entity,
    add_mentions,
    dismiss,
    edit,
    follow,
    join_entities,
    mark,
    remove_mention,
    remove_topic,
    retext,
    set_category,
    set_pseudonym,
    name_speaker,
    set_topic,
    validate,
)
from alumenans.document.transcript import from_machine_turns, span_words


def interview_of(*texts):
    """An interview with one turn per text, the speakers alternating, one
    word per second. Words are numbered from 1 through the turns."""

    turns = []
    clock = 0.0
    for index, text in enumerate(texts):
        words = []
        for word in text.split():
            words.append({"text": word, "start": clock, "end": clock + 0.8, "confidence": 0.9})
            clock += 1.0
        turns.append({"speaker": index % 2 + 1, "words": words})
    return Interview(transcript=from_machine_turns(turns))


def mentioned(interview):
    """Each mention as (its words, its entity), in the order of the text."""

    transcript = interview.transcript
    found = sorted(
        (transcript.positions[mention.span[0]], mention) for mention in interview.mentions
    )
    return [
        (" ".join(word.text for word in span_words(transcript, mention.span)), mention.entity)
        for _, mention in found
    ]


def checked(interview):
    validate(interview)
    return interview


class FollowTests(unittest.TestCase):
    def test_a_corrected_name_is_still_a_mention(self):
        before = add_entity(interview_of("по Морем гуляли"), [(2, 2)], "person", "Персона 1")
        after = checked(retext(before, 1, "по Марем гуляли"))
        self.assertEqual(mentioned(after), [("Марем", 1)])
        self.assertEqual(after.revision, before.revision + 1)

    def test_a_mention_follows_its_words_into_what_replaced_them(self):
        before = add_entity(interview_of("звонил ИванПетров вчера"), [(2, 2)], "person", None)
        after = checked(retext(before, 1, "звонил Иван Петров вчера"))
        self.assertEqual(mentioned(after), [("Иван Петров", 1)])

    def test_a_word_typed_inside_a_mention_belongs_to_it_and_one_next_to_it_does_not(self):
        before = add_entity(interview_of("звонил Иван Петров вчера"), [(2, 3)], "person", None)
        after = checked(retext(before, 1, "звонил мой Иван Иванович Петров сам вчера"))
        self.assertEqual(mentioned(after), [("Иван Иванович Петров", 1)])

    def test_a_mention_goes_with_its_words_and_the_entity_with_its_last_mention(self):
        before = add_entity(interview_of("звонил Иван Петров", "Иван да"), [(2, 3), (4, 4)], "person", "Персона 1")
        shorter = checked(retext(before, 1, "звонил Иван"))
        self.assertEqual(mentioned(shorter), [("Иван", 1), ("Иван", 1)])
        one_left = checked(retext(shorter, 1, "звонил"))
        self.assertEqual(mentioned(one_left), [("Иван", 1)])
        none_left = checked(retext(one_left, 2, "да"))
        self.assertEqual(none_left.mentions, frozenset())
        self.assertEqual(none_left.entities, {})
        self.assertEqual(none_left.next_entity_id, 2)

    def test_a_turn_split_inside_a_mention_cuts_it_in_two(self):
        before = add_entity(interview_of("звонил Иван Петров вчера"), [(2, 3)], "person", None)
        split = checked(edit(before, SplitTurn(1, 2)))
        self.assertEqual(mentioned(split), [("Иван", 1), ("Петров", 1)])
        merged = checked(edit(split, MergeTurns(1)))
        self.assertEqual(mentioned(merged), [("Иван", 1), ("Петров", 1)])

    def test_mentions_side_by_side_stay_apart_when_their_words_are_replaced_together(self):
        before = interview_of("Иван Петров Анна Смирнова")
        before = add_entity(before, [(1, 2)], "person", None)
        before = add_entity(before, [(3, 4)], "person", None)
        # Two words become three: each old word maps to all three new ones.
        after = checked(edit(before, ReplaceWords(1, 1, 2, ("Пет", "ров", "Аня"))))
        self.assertEqual(mentioned(after), [("Иван Пет ров Аня", 1), ("Смирнова", 2)])

    def test_a_dismissal_stays_while_its_words_read_the_same(self):
        before = dismiss(interview_of("ну вот вот так", "да"), [(2, 3)], PROOFREADING)
        after = retext(before, 1, "Ну, вот - вот! так")
        after = checked(retext(after, 2, "да нет"))
        [dismissal] = after.dismissals
        self.assertEqual(dismissal.of, PROOFREADING)
        self.assertEqual(
            [word.text for word in span_words(after.transcript, dismissal.span)],
            ["вот", "-", "вот!"],
        )

    def test_a_reworded_dismissal_goes(self):
        before = dismiss(interview_of("ну вот вот так"), [(2, 3)], PROOFREADING)
        for text in ("ну вот тот так", "ну вот и вот так", "ну вот так", "ну во т вот так"):
            with self.subTest(text=text):
                after = checked(retext(before, 1, text))
                self.assertEqual(after.dismissals, frozenset())

    def test_a_turn_split_inside_a_dismissal_cuts_it_in_two(self):
        before = dismiss(interview_of("ну вот вот так"), [(2, 3)], PROOFREADING)
        after = checked(edit(before, SplitTurn(1, 2)))
        self.assertEqual(after.dismissals, {Dismissal((2, 2), PROOFREADING), Dismissal((3, 3), PROOFREADING)})

    def test_a_topic_mark_goes_with_its_turn(self):
        before = set_topic(set_topic(interview_of("раз", "два"), 1, "Детство"), 2, "Работа")
        after = checked(retext(before, 2, ""))
        self.assertEqual(after.topics, {1: "Детство"})

    def test_an_edit_that_changes_nothing_returns_the_same_interview(self):
        before = add_entity(interview_of("звонил Иван"), [(2, 2)], "person", None)
        self.assertIs(retext(before, 1, "звонил Иван"), before)
        self.assertIs(edit(before, SetSpeaker(1, 1)), before)

    def test_a_change_of_speaker_moves_nothing(self):
        before = add_entity(interview_of("звонил Иван"), [(2, 2)], "person", None)
        after = checked(edit(before, SetSpeaker(1, 2)))
        self.assertEqual(after.mentions, before.mentions)
        self.assertEqual(after.revision, before.revision + 1)


class AnonymizationTests(unittest.TestCase):
    def test_a_new_entity_gets_the_next_identifier_and_its_mentions(self):
        start = interview_of("звонил Иван Петров", "Иван из Москвы")
        after = checked(add_entity(start, [(2, 3), (4, 4)], "person", "  Персона  1 "))
        after = checked(add_entity(after, [(6, 6)], "place:city", " "))
        self.assertEqual(
            after.entities,
            {1: Entity(1, "person", "Персона 1"), 2: Entity(2, "place:city", None)},
        )
        self.assertEqual(mentioned(after), [("Иван Петров", 1), ("Иван", 1), ("Москвы", 2)])
        self.assertEqual((after.next_entity_id, after.revision), (3, 2))

    def test_a_mention_laid_over_others_replaces_them(self):
        start = interview_of("звонил Иван Петров", "Иван да")
        start = add_entity(start, [(2, 2), (4, 4)], "person", None)
        start = add_entity(start, [(3, 3)], "person", None)
        longer = checked(add_mentions(start, [(2, 3)], 1))
        self.assertEqual(mentioned(longer), [("Иван Петров", 1), ("Иван", 1)])
        self.assertEqual(longer.entities.keys(), {1})

    def test_a_mention_moves_to_another_entity(self):
        start = interview_of("Иван и Иван")
        start = add_entity(start, [(1, 1), (3, 3)], "person", "Персона 1")
        moved = checked(add_entity(start, [(3, 3)], "person", "Персона 2"))
        self.assertEqual(mentioned(moved), [("Иван", 1), ("Иван", 2)])

    def test_a_mention_takes_back_not_personal_data_said_about_its_words(self):
        start = interview_of("звонил Иван Петров")
        start = dismiss(start, [(2, 2)], PERSONAL_DATA)
        start = dismiss(start, [(2, 2)], PROOFREADING)
        after = checked(add_entity(start, [(2, 3)], "person", None))
        self.assertEqual(after.dismissals, {Dismissal((2, 2), PROOFREADING)})

    def test_marking_by_hand_takes_every_other_place_with_the_same_words(self):
        start = interview_of("у Анны Павловны был «Анны Павловны» дом", "Анны Павловны, да. анны павловны")
        start = add_entity(start, [(6, 6)], "person", None)  # the second "Павловны»"
        marked = checked(mark(start, (2, 3), "person", "Персона 2"))
        # Not where something is mentioned already, and not in lower case.
        self.assertEqual(mentioned(marked), [("Анны Павловны", 2), ("Павловны»", 1), ("Анны Павловны,", 2)])
        # The chosen words themselves replace what was mentioned there.
        over = checked(mark(start, (5, 6), "org", "Организация 1"))
        self.assertEqual(mentioned(over)[1], ("«Анны Павловны»", 2))
        self.assertEqual(over.entities.keys(), {2})

    def test_mentions_that_do_not_fit_are_refused(self):
        start = add_entity(interview_of("звонил Иван Петров", "да"), [(2, 2)], "person", None)
        for spans, entity in (
            ([(3, 4)], 1),  # crosses a turn
            ([(3, 2)], 1),  # backwards
            ([(3, 99)], 1),  # no such word
            ([(1, 2), (2, 3)], 1),  # overlap each other
            ([(3, 3)], 7),  # no such entity
            ([], 1),
        ):
            with self.subTest(spans=spans, entity=entity):
                with self.assertRaises(EditError):
                    add_mentions(start, spans, entity)
        with self.assertRaises(EditError):
            add_entity(start, [], "person", None)

    def test_removing_the_last_mention_removes_the_entity(self):
        start = add_entity(interview_of("звонил Иван Петров"), [(2, 2)], "person", None)
        after = checked(remove_mention(start, (2, 2)))
        self.assertEqual((after.mentions, after.entities), (frozenset(), {}))
        with self.assertRaises(EditError):
            remove_mention(after, (2, 2))

    def test_joined_entities_keep_the_category_and_pseudonym_of_the_one_joined_into(self):
        start = interview_of("Иван и Ваня")
        start = add_entity(start, [(1, 1)], "person", "Персона 1")
        start = add_entity(start, [(3, 3)], "org", None)
        after = checked(join_entities(start, 2, 1))
        self.assertEqual(mentioned(after), [("Иван", 1), ("Ваня", 1)])
        self.assertEqual(after.entities, {1: Entity(1, "person", "Персона 1")})
        self.assertIs(join_entities(after, 1, 1), after)
        with self.assertRaises(EditError):
            join_entities(after, 2, 1)

    def test_category_and_pseudonym_change_one_at_a_time(self):
        start = add_entity(interview_of("из Сан-Диего"), [(2, 2)], "org", "Организация 1")
        place = checked(set_category(start, 1, "place:city"))
        self.assertEqual(place.entities[1], Entity(1, "place:city", "Организация 1"))
        visible = checked(set_pseudonym(place, 1, ""))
        self.assertEqual(visible.entities[1], Entity(1, "place:city", None))
        self.assertEqual(visible.revision, start.revision + 2)
        self.assertIs(set_pseudonym(visible, 1, None), visible)
        self.assertIs(set_category(visible, 1, "place:city"), visible)
        with self.assertRaises(EditError):
            set_category(visible, 2, "person")


class OtherDecisionTests(unittest.TestCase):
    def test_dismissals_are_kept_per_span_and_what_they_say_no_to(self):
        start = interview_of("ну вот вот так", "да")
        after = checked(dismiss(start, [(2, 3), (5, 5)], PROOFREADING))
        after = checked(dismiss(after, [(2, 3)], PERSONAL_DATA))
        self.assertEqual(len(after.dismissals), 3)
        self.assertIs(dismiss(after, [(2, 3)], PROOFREADING), after)
        with self.assertRaises(EditError):
            dismiss(after, [(4, 5)], PROOFREADING)

    def test_topic_marks_are_placed_renamed_and_removed(self):
        start = interview_of("раз", "два")
        marked = checked(set_topic(start, 2, " Работа "))
        self.assertEqual(marked.topics, {2: "Работа"})
        self.assertEqual(set_topic(marked, 2, "").topics, {2: ""})
        self.assertEqual(remove_topic(marked, 2).topics, {})
        self.assertIs(remove_topic(start, 2), start)
        with self.assertRaises(EditError):
            set_topic(start, 3, "Детство")

    def test_a_named_speaker_is_an_entity(self):
        start = interview_of("раз", "два Ирина")
        named = checked(name_speaker(start, 2, "  Ирина   Михайлова ", "Персона 1"))
        self.assertEqual(named.speakers, {2: SpeakerName("Ирина Михайлова", 1)})
        self.assertEqual(named.entities, {1: Entity(1, "person", "Персона 1")})
        # Another name for the same speaker keeps the entity as it is.
        renamed = checked(name_speaker(named, 2, "Ира", "Персона 5"))
        self.assertEqual(renamed.speakers, {2: SpeakerName("Ира", 1)})
        self.assertEqual(renamed.entities, named.entities)
        # The entity lives while the speaker or a mention needs it.
        both = checked(add_mentions(renamed, [(3, 3)], 1))
        unnamed = checked(name_speaker(both, 2, " ", None))
        self.assertEqual((unnamed.speakers, unnamed.entities.keys()), ({}, {1}))
        self.assertEqual(checked(name_speaker(renamed, 2, "", None)).entities, {})
        self.assertIs(name_speaker(start, 2, "", None), start)

    def test_a_speaker_goes_with_the_entity_it_is_joined_into(self):
        start = add_entity(interview_of("раз", "два Ирина"), [(3, 3)], "person", "Персона 1")
        named = name_speaker(start, 2, "Ирина Михайлова", "Персона 2")
        joined = checked(join_entities(named, 2, 1))
        self.assertEqual(joined.speakers, {2: SpeakerName("Ирина Михайлова", 1)})
        self.assertEqual(joined.entities.keys(), {1})


class ValidateTests(unittest.TestCase):
    def test_each_broken_rule_is_reported(self):
        sound = add_entity(interview_of("звонил Иван Петров", "да"), [(2, 2)], "person", None)
        validate(sound)
        entity = sound.entities[1]
        broken = {
            "not a run inside one turn": [
                replace(sound, mentions=frozenset({Mention((3, 4), 1)})),
                replace(sound, dismissals=frozenset({Dismissal((2, 99), PROOFREADING)})),
            ],
            "overlap": [replace(sound, mentions=frozenset({Mention((1, 2), 1), Mention((2, 3), 1)}))],
            "not issued": [
                replace(sound, next_entity_id=1),
                replace(sound, entities={1: replace(entity, id=2)}),
            ],
            "not exactly those": [
                replace(sound, mentions=frozenset()),
                replace(sound, entities={}),
                replace(sound, entities={1: entity, 2: replace(entity, id=2)}, next_entity_id=3),
            ],
            "does not exist": [replace(sound, topics={9: ""})],
        }
        for message, interviews in broken.items():
            for interview in interviews:
                with self.subTest(message=message):
                    with self.assertRaisesRegex(InvalidInterview, message):
                        validate(interview)


VOCABULARY = "да нет Иван Петров, из Москвы - вот э-э-э 2024 привет".split()


def scrambled(rng, text):
    words = text.split()
    for _ in range(rng.randint(1, 3)):
        at = rng.randrange(len(words) + 1)
        words[at : at + rng.randint(0, 2)] = rng.choices(VOCABULARY, k=rng.randint(0, 2))
    return " ".join(words)


def random_span(rng, transcript):
    turn = rng.choice(transcript.turns)
    first = rng.randrange(len(turn.words))
    last = min(len(turn.words) - 1, first + rng.randint(0, 2))
    return turn.words[first].id, turn.words[last].id


def covered(interview):
    """The words that lie in a mention."""

    return {
        word.id
        for mention in interview.mentions
        for word in span_words(interview.transcript, mention.span)
    }


class AnySequenceOfActionsTests(unittest.TestCase):
    def text_edit(self, rng, before):
        """A random edit of the text. Checks that no edit uncovers a word."""

        transcript = before.transcript
        turn = rng.choice(transcript.turns)
        kind = rng.choice(("retext", "retext", "retext", "split", "merge", "speaker"))
        try:
            if kind == "retext":
                changed, mapping = editing.retext(transcript, turn.id, scrambled(rng, turn.text))
            elif kind == "split":
                changed, mapping = editing.apply(transcript, SplitTurn(turn.id, rng.randint(1, 3)))
            elif kind == "merge":
                changed, mapping = editing.apply(transcript, MergeTurns(turn.id))
            else:
                changed, mapping = editing.apply(transcript, SetSpeaker(turn.id, rng.randint(1, 2)))
        except EditError:
            return before
        after = follow(before, changed, mapping)
        self.assertIs(after.transcript, changed)
        still = {
            successor
            for word_id in covered(before)
            for successor in mapping.replaced.get(word_id, (word_id,))
        }
        self.assertLessEqual(still, covered(after))
        return after

    def decision(self, rng, before):
        span = random_span(rng, before.transcript)
        entities = sorted(before.entities)
        kind = rng.choice(("entity", "mention", "remove", "join", "pseudonym", "dismiss", "topic", "speaker", "mark"))
        if kind == "speaker":
            return name_speaker(before, rng.randint(1, 2), rng.choice(("Ирина", "", "Иван")), "Персона 3")
        if kind == "mark":
            return mark(before, span, "person", None)
        if kind == "entity":
            return add_entity(before, [span], "person", rng.choice(("Персона 1", None)))
        if kind == "mention" and entities:
            return add_mentions(before, [span], rng.choice(entities))
        if kind == "remove" and before.mentions:
            return remove_mention(before, rng.choice(sorted(before.mentions, key=str)).span)
        if kind == "join" and entities:
            return join_entities(before, rng.choice(entities), rng.choice(entities))
        if kind == "pseudonym" and entities:
            return set_pseudonym(before, rng.choice(entities), rng.choice(("Персона 2", None)))
        if kind == "dismiss":
            return dismiss(before, [span], rng.choice((PROOFREADING, PERSONAL_DATA)))
        return set_topic(before, rng.choice(before.transcript.turns).id, "тема")

    def test_random_actions_keep_the_interview_sound(self):
        for seed in range(40):
            rng = random.Random(seed)
            interview = interview_of(
                *(" ".join(rng.choices(VOCABULARY, k=rng.randint(1, 8))) for _ in range(rng.randint(1, 5)))
            )
            for step in range(150):
                if not interview.transcript.turns:
                    break
                with self.subTest(seed=seed, step=step):
                    before = interview
                    if rng.random() < 0.5:
                        interview = self.text_edit(rng, before)
                    else:
                        interview = self.decision(rng, before)
                    validate(interview)
                    if interview is not before:
                        self.assertEqual(interview.revision, before.revision + 1)
                        self.assertNotEqual(replace(interview, revision=before.revision), before)


if __name__ == "__main__":
    unittest.main()
