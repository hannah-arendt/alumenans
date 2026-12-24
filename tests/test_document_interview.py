"""The interview value: what a person decided, how it follows edits of the
text, and what must hold after any sequence of actions."""

import random
import unittest
from dataclasses import replace

from alumenans.document import editing
from alumenans.document.editing import EditError
from alumenans.document.interview import (
    Apart,
    Dismissal,
    Entity,
    Hint,
    Interview,
    InvalidInterview,
    Masked,
    Mention,
    SpeakerName,
    Visible,
    add_entity,
    add_mentions,
    dismiss,
    follow,
    join_entities,
    keep_apart,
    mark,
    merge_into_previous,
    name_speaker,
    remove_mention,
    remove_topic,
    rename,
    replace_spans,
    restore,
    retext,
    set_category,
    set_decision,
    set_speaker,
    set_topic,
    split_at,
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


def texts(interview):
    return [turn.text for turn in interview.transcript.turns]


class CompoundEditTests(unittest.TestCase):
    def test_spans_are_replaced_one_after_another(self):
        after = replace_spans(interview_of("so uh we went", "uh yes"), [((2, 2), "um"), ((5, 5), "oh well")])
        validate(after)
        self.assertEqual(texts(after), ["so um we went", "oh well yes"])

    def test_punctuation_alone_goes_to_the_word_in_front(self):
        after = replace_spans(interview_of("so uh, we went"), [((2, 2), ",")])
        validate(after)
        self.assertEqual(texts(after), ["so, we went"])

    def test_punctuation_alone_at_the_start_of_a_turn_is_dropped(self):
        after = replace_spans(interview_of("uh, we went"), [((1, 1), ",")])
        self.assertEqual(texts(after), ["we went"])

    def test_a_span_across_turns_is_not_replaced(self):
        with self.assertRaises(EditError):
            replace_spans(interview_of("one two", "three"), [((2, 3), "x")])

    def test_a_turn_is_cut_where_the_text_is_cut_also_inside_a_word(self):
        after = split_at(interview_of("goodmorning to you"), 1, "good", "morning to you")
        validate(after)
        self.assertEqual(texts(after), ["good", "morning to you"])

    def test_a_turn_joins_the_one_before_it_by_the_same_speaker(self):
        start = split_at(interview_of("one two three"), 1, "one", "two three")
        [first, second] = start.transcript.turns
        self.assertEqual(texts(merge_into_previous(start, second.id)), ["one two three"])
        with self.assertRaises(EditError):
            merge_into_previous(start, first.id)
        with self.assertRaises(EditError):
            merge_into_previous(interview_of("one", "two"), 2)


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
        before = add_entity(interview_of("по Морем гуляли"), [(2, 2)], "person", Masked("Персона 1"))
        after = checked(retext(before, 1, "по Марем гуляли"))
        self.assertEqual(mentioned(after), [("Марем", 1)])
        self.assertEqual(after.revision, before.revision + 1)

    def test_a_mention_follows_its_words_into_what_replaced_them(self):
        before = add_entity(interview_of("звонил ИванПетров вчера"), [(2, 2)], "person", Visible())
        after = checked(retext(before, 1, "звонил Иван Петров вчера"))
        self.assertEqual(mentioned(after), [("Иван Петров", 1)])

    def test_a_word_typed_inside_a_mention_belongs_to_it_and_one_next_to_it_does_not(self):
        before = add_entity(interview_of("звонил Иван Петров вчера"), [(2, 3)], "person", Visible())
        after = checked(retext(before, 1, "звонил мой Иван Иванович Петров сам вчера"))
        self.assertEqual(mentioned(after), [("Иван Иванович Петров", 1)])

    def test_a_mention_goes_with_its_words_and_the_entity_with_its_last_mention(self):
        before = add_entity(interview_of("звонил Иван Петров", "Иван да"), [(2, 3), (4, 4)], "person", Masked("Персона 1"))
        shorter = checked(retext(before, 1, "звонил Иван"))
        self.assertEqual(mentioned(shorter), [("Иван", 1), ("Иван", 1)])
        one_left = checked(retext(shorter, 1, "звонил"))
        self.assertEqual(mentioned(one_left), [("Иван", 1)])
        none_left = checked(retext(one_left, 2, "да"))
        self.assertEqual(none_left.mentions, frozenset())
        self.assertEqual(none_left.entities, {})
        self.assertEqual(none_left.next_entity_id, 2)

    def test_a_turn_split_inside_a_mention_cuts_it_in_two(self):
        before = add_entity(interview_of("звонил Иван Петров вчера"), [(2, 3)], "person", Visible())
        split = checked(split_at(before, 1, "звонил Иван", "Петров вчера"))
        self.assertEqual(mentioned(split), [("Иван", 1), ("Петров", 1)])
        merged = checked(merge_into_previous(split, split.transcript.turns[1].id))
        self.assertEqual(mentioned(merged), [("Иван", 1), ("Петров", 1)])

    def test_mentions_side_by_side_stay_apart_when_their_words_are_replaced_together(self):
        before = interview_of("Иван Петров Анна Смирнова")
        before = add_entity(before, [(1, 2)], "person", Visible())
        before = add_entity(before, [(3, 4)], "person", Visible())
        # Two words become three: each old word maps to all three new ones.
        after = checked(replace_spans(before, [((2, 3), "Пет ров Аня")]))
        self.assertEqual(mentioned(after), [("Иван Пет ров Аня", 1), ("Смирнова", 2)])

    def test_a_dismissal_stays_while_its_words_read_the_same(self):
        before = dismiss(interview_of("ну вот вот так", "да"), [(2, 3)], Hint.PROOFREADING)
        after = retext(before, 1, "Ну, вот - вот! так")
        after = checked(retext(after, 2, "да нет"))
        [dismissal] = after.dismissals
        self.assertEqual(dismissal.of, Hint.PROOFREADING)
        self.assertEqual(
            [word.text for word in span_words(after.transcript, dismissal.span)],
            ["вот", "-", "вот!"],
        )

    def test_a_reworded_dismissal_goes(self):
        before = dismiss(interview_of("ну вот вот так"), [(2, 3)], Hint.PROOFREADING)
        for text in ("ну вот тот так", "ну вот и вот так", "ну вот так", "ну во т вот так"):
            with self.subTest(text=text):
                after = checked(retext(before, 1, text))
                self.assertEqual(after.dismissals, frozenset())

    def test_a_turn_split_inside_a_dismissal_cuts_it_in_two(self):
        before = dismiss(interview_of("ну вот вот так"), [(2, 3)], Hint.PROOFREADING)
        after = checked(split_at(before, 1, "ну вот", "вот так"))
        self.assertEqual(after.dismissals, {Dismissal((2, 2), Hint.PROOFREADING), Dismissal((3, 3), Hint.PROOFREADING)})

    def test_what_is_apart_moves_with_its_words(self):
        before = add_entity(interview_of("звонил Иван Петров", "Иван да"), [(2, 3), (4, 4)], "person")
        before = keep_apart(before, 1, [(2, 3)])
        corrected = checked(retext(before, 1, "звонил мне Ваня Петров"))
        self.assertEqual(corrected.aparts, {Apart((corrected.transcript.turns[0].words[2].id, 3), 1)})
        split = checked(split_at(before, 1, "звонил Иван", "Петров"))
        self.assertEqual(split.aparts, {Apart((2, 2), 1), Apart((3, 3), 1)})
        self.assertEqual(checked(retext(before, 1, "звонил")).aparts, frozenset())
        # It goes with the entity too.
        self.assertEqual(checked(retext(before, 2, "да")).aparts, frozenset())

    def test_a_topic_mark_goes_with_its_turn(self):
        before = set_topic(set_topic(interview_of("раз", "два"), 1, "Детство"), 2, "Работа")
        after = checked(retext(before, 2, ""))
        self.assertEqual(after.topics, {1: "Детство"})

    def test_an_edit_that_changes_nothing_returns_the_same_interview(self):
        before = add_entity(interview_of("звонил Иван"), [(2, 2)], "person", Visible())
        self.assertIs(retext(before, 1, "звонил Иван"), before)
        self.assertIs(set_speaker(before, 1, 1), before)

    def test_a_change_of_speaker_moves_nothing(self):
        before = add_entity(interview_of("звонил Иван"), [(2, 2)], "person", Visible())
        after = checked(set_speaker(before, 1, 2))
        self.assertEqual(after.mentions, before.mentions)
        self.assertEqual(after.revision, before.revision + 1)


class AnonymizationTests(unittest.TestCase):
    def test_a_new_entity_gets_the_next_identifier_and_its_mentions(self):
        start = interview_of("звонил Иван Петров", "Иван из Москвы")
        after = checked(add_entity(start, [(2, 3), (4, 4)], "person", Masked("  Персона  1 ")))
        after = checked(add_entity(after, [(6, 6)], "place:city", Visible()))
        self.assertEqual(
            after.entities,
            {1: Entity(1, "person", Masked("Персона 1")), 2: Entity(2, "place:city", Visible())},
        )
        self.assertEqual(mentioned(after), [("Иван Петров", 1), ("Иван", 1), ("Москвы", 2)])
        self.assertEqual((after.next_entity_id, after.revision), (3, 2))

    def test_a_mention_laid_over_others_replaces_them(self):
        start = interview_of("звонил Иван Петров", "Иван да")
        start = add_entity(start, [(2, 2), (4, 4)], "person", Visible())
        start = add_entity(start, [(3, 3)], "person", Visible())
        longer = checked(add_mentions(start, [(2, 3)], 1))
        self.assertEqual(mentioned(longer), [("Иван Петров", 1), ("Иван", 1)])
        self.assertEqual(longer.entities.keys(), {1})

    def test_a_mention_moves_to_another_entity(self):
        start = interview_of("Иван и Иван")
        start = add_entity(start, [(1, 1), (3, 3)], "person", Masked("Персона 1"))
        moved = checked(add_entity(start, [(3, 3)], "person", Masked("Персона 2")))
        self.assertEqual(mentioned(moved), [("Иван", 1), ("Иван", 2)])

    def test_a_mention_takes_back_not_personal_data_said_about_its_words(self):
        start = interview_of("звонил Иван Петров")
        start = dismiss(start, [(2, 2)], Hint.PERSONAL_DATA)
        start = dismiss(start, [(2, 2)], Hint.PROOFREADING)
        after = checked(add_entity(start, [(2, 3)], "person", Visible()))
        self.assertEqual(after.dismissals, {Dismissal((2, 2), Hint.PROOFREADING)})

    def test_marking_by_hand_takes_every_other_place_with_the_same_words(self):
        start = interview_of("у Анны Павловны был «Анны Павловны» дом", "Анны Павловны, да. анны павловны")
        start = add_entity(start, [(6, 6)], "person", Visible())  # the second "Павловны»"
        marked = checked(mark(start, (2, 3), "person"))
        # Not where something is mentioned already, and not in lower case.
        self.assertEqual(mentioned(marked), [("Анны Павловны", 2), ("Павловны»", 1), ("Анны Павловны,", 2)])
        # The chosen words themselves replace what was mentioned there.
        over = checked(mark(start, (5, 6), "org"))
        self.assertEqual(mentioned(over)[1], ("«Анны Павловны»", 2))
        self.assertEqual(over.entities, {2: Entity(2, "org", Masked())})
        # Marked as a name of an entity there is, all of them are its mentions.
        known = checked(mark(start, (2, 3), "person", 1))
        self.assertEqual([entity for _, entity in mentioned(known)], [1, 1, 1])

    def test_mentions_that_do_not_fit_are_refused(self):
        start = add_entity(interview_of("звонил Иван Петров", "да"), [(2, 2)], "person", Visible())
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
            add_entity(start, [], "person", Visible())

    def test_removing_the_last_mention_removes_the_entity(self):
        start = add_entity(interview_of("звонил Иван Петров"), [(2, 2)], "person", Visible())
        after = checked(remove_mention(start, (2, 2)))
        self.assertEqual((after.mentions, after.entities), (frozenset(), {}))
        with self.assertRaises(EditError):
            remove_mention(after, (2, 2))

    def test_joined_entities_keep_the_category_and_decision_of_the_one_joined_into(self):
        start = interview_of("Иван и Ваня")
        start = add_entity(start, [(1, 1)], "person", Masked("Персона 1"))
        start = rename(add_entity(start, [(3, 3)], "org", Visible()), 2, "The neighbour")
        after = checked(join_entities(start, 2, 1))
        self.assertEqual(mentioned(after), [("Иван", 1), ("Ваня", 1)])
        # A name it did not have comes with the one joined in.
        self.assertEqual(after.entities, {1: Entity(1, "person", Masked("Персона 1"), "The neighbour")})
        self.assertIs(join_entities(after, 1, 1), after)
        with self.assertRaises(EditError):
            join_entities(after, 2, 1)
        named = rename(start, 1, "Ivan")
        self.assertEqual(join_entities(named, 2, 1).entities[1].name, "Ivan")

    def test_category_decision_and_name_change_one_at_a_time(self):
        start = add_entity(interview_of("из Сан-Диего"), [(2, 2)], "org", Masked(" Организация  1 "))
        place = checked(set_category(start, 1, "place:city"))
        self.assertEqual(place.entities[1], Entity(1, "place:city", Masked("Организация 1")))
        visible = checked(set_decision(place, 1, Visible()))
        self.assertEqual(visible.entities[1], Entity(1, "place:city", Visible()))
        self.assertEqual(visible.revision, start.revision + 2)
        self.assertIs(set_decision(visible, 1, Visible()), visible)
        self.assertIs(set_category(visible, 1, "place:city"), visible)
        # A blank pseudonym is the one that is worked out.
        self.assertEqual(set_decision(visible, 1, Masked(" ")).entities[1].decision, Masked())
        named = checked(rename(visible, 1, "  the  town "))
        self.assertEqual(named.entities[1], Entity(1, "place:city", Visible(), "the town"))
        self.assertIs(rename(named, 1, "the town"), named)
        self.assertEqual(rename(named, 1, " ").entities[1].name, None)
        with self.assertRaises(EditError):
            set_category(visible, 2, "person")

    def test_a_place_moved_out_names_nothing_and_is_apart_from_what_it_left(self):
        start = add_entity(interview_of("звонил Иван Петров", "Иван да"), [(2, 3), (4, 4)], "person")
        moved = checked(keep_apart(start, 1, [(4, 4)]))
        self.assertEqual(mentioned(moved), [("Иван Петров", 1)])
        self.assertEqual(moved.aparts, {Apart((4, 4), 1)})
        self.assertIs(keep_apart(moved, 1, [(4, 4)]), moved)
        # Put into another entity, it stays apart from the first.
        other = checked(add_entity(moved, [(4, 4)], "person"))
        self.assertEqual(other.aparts, {Apart((4, 4), 1)})
        # What the person says later wins: put back, it is apart no longer.
        self.assertEqual(checked(add_mentions(other, [(4, 4)], 1)).aparts, frozenset())
        # The last place moved out leaves no entity to be apart from.
        alone = checked(keep_apart(moved, 1, [(2, 3)]))
        self.assertEqual((alone.entities, alone.aparts), ({}, frozenset()))

    def test_words_are_kept_apart_from_an_entity_they_never_named(self):
        start = add_entity(interview_of("звонил Иван Петров", "Иван да"), [(2, 3)], "person")
        apart = checked(keep_apart(start, 1, [(4, 4)]))
        self.assertEqual((apart.mentions, apart.aparts), (start.mentions, {Apart((4, 4), 1)}))
        self.assertIs(keep_apart(apart, 1, [(4, 4)]), apart)
        # A longer wording over a mention stays apart; a mention over it takes that back.
        longer = checked(keep_apart(add_entity(start, [(4, 4)], "person"), 2, [(4, 5)]))
        self.assertEqual(longer.aparts, {Apart((4, 5), 2)})
        short = checked(keep_apart(start, 1, [(2, 2)]))
        self.assertEqual((mentioned(short), short.aparts), ([("Иван Петров", 1)], frozenset()))
        # A speaker's name too, whether it named another entity or none.
        named = add_entity(name_speaker(start, 2, "Иван"), [], "person", speakers=[2])
        kept = checked(keep_apart(named, 1, speakers=[2]))
        self.assertEqual(kept.speakers, {2: SpeakerName("Иван", 2, frozenset({1}))})
        for spans, speakers, entity in (([(4, 4)], [], 7), ([(3, 4)], [], 1), ([], [1], 1)):
            with self.assertRaises(EditError):
                keep_apart(named, entity, spans, speakers)

    def test_what_was_apart_from_a_joined_entity_is_apart_from_the_one_joined_into(self):
        start = interview_of("Иван и Иван и Ваня")
        start = add_entity(start, [(1, 1), (3, 3)], "person")
        start = add_entity(keep_apart(start, 1, [(3, 3)]), [(5, 5)], "person")
        joined = checked(join_entities(start, 1, 2))
        self.assertEqual(joined.aparts, {Apart((3, 3), 2)})
        # Unless it is one of the two: joining them says they belong together.
        both = add_mentions(start, [(3, 3)], 2)
        self.assertEqual(both.aparts, {Apart((3, 3), 1)})
        self.assertEqual(checked(join_entities(both, 1, 2)).aparts, frozenset())
        self.assertEqual(checked(join_entities(both, 2, 1)).aparts, frozenset())


class OtherDecisionTests(unittest.TestCase):
    def test_dismissals_are_kept_per_span_and_what_they_say_no_to(self):
        start = interview_of("ну вот вот так", "да")
        after = checked(dismiss(start, [(2, 3), (5, 5)], Hint.PROOFREADING))
        after = checked(dismiss(after, [(2, 3)], Hint.PERSONAL_DATA))
        self.assertEqual(len(after.dismissals), 3)
        self.assertIs(dismiss(after, [(2, 3)], Hint.PROOFREADING), after)
        with self.assertRaises(EditError):
            dismiss(after, [(4, 5)], Hint.PROOFREADING)

    def test_words_that_are_not_personal_data_name_nothing_until_put_back(self):
        start = add_entity(interview_of("звонил Иван Петров", "Иван да"), [(2, 3), (4, 4)], "person")
        flagged = checked(dismiss(start, [(2, 2)], Hint.PROOFREADING))
        self.assertEqual(flagged.mentions, start.mentions)
        thrown = checked(dismiss(flagged, [(2, 3), (4, 4)], Hint.PERSONAL_DATA))
        self.assertEqual((thrown.mentions, thrown.entities), (frozenset(), {}))
        back = checked(restore(thrown, [(2, 3)]))
        self.assertEqual(back.dismissals, {Dismissal((2, 2), Hint.PROOFREADING), Dismissal((4, 4), Hint.PERSONAL_DATA)})
        self.assertIs(restore(back, [(2, 3)]), back)
        # A mention that only shares words with them stays: the "no" was to another wording.
        for other in ((3, 3), (1, 2), (1, 3)):
            self.assertEqual(checked(dismiss(start, [other], Hint.PERSONAL_DATA)).mentions, start.mentions)

    def test_topic_marks_are_placed_renamed_and_removed(self):
        start = interview_of("раз", "два")
        marked = checked(set_topic(start, 2, " Работа "))
        self.assertEqual(marked.topics, {2: "Работа"})
        self.assertEqual(set_topic(marked, 2, "").topics, {2: ""})
        self.assertEqual(remove_topic(marked, 2).topics, {})
        self.assertIs(remove_topic(start, 2), start)
        with self.assertRaises(EditError):
            set_topic(start, 3, "Детство")

    def test_a_speakers_name_names_an_entity_once_the_person_says_so(self):
        start = interview_of("раз", "два Ирина")
        named = checked(name_speaker(start, 2, "  Ирина   Михайлова "))
        self.assertEqual(named.speakers, {2: SpeakerName("Ирина Михайлова")})
        self.assertEqual(named.entities, {})
        with self.assertRaises(EditError):
            add_entity(named, [], "person", speakers=[1])
        person = checked(add_entity(named, [(3, 3)], "person", Masked("Персона 1"), speakers=[2]))
        self.assertEqual(person.speakers, {2: SpeakerName("Ирина Михайлова", 1)})
        self.assertEqual(mentioned(person), [("Ирина", 1)])
        # Another name for the same speaker keeps the entity as it is.
        renamed = checked(name_speaker(person, 2, "Ира"))
        self.assertEqual(renamed.speakers, {2: SpeakerName("Ира", 1)})
        self.assertEqual(renamed.entities, person.entities)
        # The entity lives while the speaker or a mention needs it.
        unnamed = checked(name_speaker(renamed, 2, " "))
        self.assertEqual((unnamed.speakers, unnamed.entities.keys()), ({}, {1}))
        alone = checked(remove_mention(renamed, (3, 3)))
        self.assertEqual(alone.entities.keys(), {1})
        self.assertEqual(checked(name_speaker(alone, 2, "")).entities, {})
        self.assertIs(name_speaker(start, 2, ""), start)

    def test_a_speakers_name_is_moved_like_any_place(self):
        start = name_speaker(interview_of("раз", "два Ирина"), 2, "Ирина")
        start = add_entity(start, [(3, 3)], "person", speakers=[2])
        out = checked(keep_apart(start, 1, speakers=[2]))
        self.assertEqual(out.speakers, {2: SpeakerName("Ирина", None, frozenset({1}))})
        self.assertIs(keep_apart(out, 1, speakers=[2]), out)
        # In an entity of its own, it is still apart from the first.
        own = checked(add_entity(out, [], "person", speakers=[2]))
        self.assertEqual(own.speakers, {2: SpeakerName("Ирина", 2, frozenset({1}))})
        # Joined with it, or put back, it is not.
        self.assertEqual(checked(join_entities(own, 1, 2)).speakers, {2: SpeakerName("Ирина", 2)})
        self.assertEqual(checked(add_mentions(own, [], 1, speakers=[2])).speakers, {2: SpeakerName("Ирина", 1)})
        # Nor when the first is gone.
        self.assertEqual(checked(remove_mention(own, (3, 3))).speakers, {2: SpeakerName("Ирина", 2)})

    def test_a_speaker_goes_with_the_entity_it_is_joined_into(self):
        start = add_entity(interview_of("раз", "два Ирина"), [(3, 3)], "person", Masked("Персона 1"))
        named = add_entity(name_speaker(start, 2, "Ирина Михайлова"), [], "person", speakers=[2])
        joined = checked(join_entities(named, 2, 1))
        self.assertEqual(joined.speakers, {2: SpeakerName("Ирина Михайлова", 1)})
        self.assertEqual(joined.entities.keys(), {1})


class ValidateTests(unittest.TestCase):
    def test_each_broken_rule_is_reported(self):
        sound = add_entity(interview_of("звонил Иван Петров", "да"), [(2, 2)], "person", Visible())
        validate(sound)
        entity = sound.entities[1]
        broken = {
            "not a run inside one turn": [
                replace(sound, mentions=frozenset({Mention((3, 4), 1)})),
                replace(sound, dismissals=frozenset({Dismissal((2, 99), Hint.PROOFREADING)})),
            ],
            "overlap": [replace(sound, mentions=frozenset({Mention((1, 2), 1), Mention((2, 3), 1)}))],
            "not issued": [
                replace(sound, next_entity_id=1),
                replace(sound, entities={1: replace(entity, id=2)}),
            ],
            "not exactly those": [
                replace(sound, mentions=frozenset()),
                replace(sound, entities={}),
                replace(sound, speakers={1: SpeakerName("Anna", 2)}),
                replace(sound, entities={1: entity, 2: replace(entity, id=2)}, next_entity_id=3),
            ],
            "does not exist": [
                replace(sound, topics={9: ""}),
                replace(sound, aparts=frozenset({Apart((3, 3), 2)})),
                replace(sound, speakers={1: SpeakerName("Anna", None, frozenset({2}))}),
            ],
            "is apart from it": [
                replace(sound, aparts=frozenset({Apart((2, 2), 1)})),
                replace(sound, speakers={1: SpeakerName("Anna", 1, frozenset({1}))}),
            ],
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
                changed, replaced = editing.retext(transcript, turn.id, scrambled(rng, turn.text))
            elif kind == "split":
                changed, replaced = editing.split_turn(transcript, turn.id, rng.randint(1, 3))
            elif kind == "merge":
                changed, replaced = editing.merge_turns(transcript, turn.id)
            else:
                changed, replaced = editing.set_speaker(transcript, turn.id, rng.randint(1, 2))
        except EditError:
            return before
        after = follow(before, changed, replaced)
        self.assertIs(after.transcript, changed)
        still = {
            successor
            for word_id in covered(before)
            for successor in replaced.get(word_id, (word_id,))
        }
        self.assertLessEqual(still, covered(after))
        return after

    def decision(self, rng, before):
        span = random_span(rng, before.transcript)
        entities = sorted(before.entities)
        kind = rng.choice(
            ("entity", "mention", "remove", "out", "join", "decision", "name", "dismiss", "restore", "topic", "speaker", "mark")
        )
        named = [speaker for speaker in before.speakers if rng.random() < 0.3]
        if kind == "speaker":
            return name_speaker(before, rng.randint(1, 2), rng.choice(("Ирина", "", "Иван")))
        if kind == "mark":
            return mark(before, span, "person", rng.choice([None, *entities]))
        if kind == "entity":
            decision = rng.choice((Masked("Персона 1"), Masked(), Visible()))
            return add_entity(before, [span], "person", decision, speakers=named)
        if kind == "mention" and entities:
            return add_mentions(before, [span], rng.choice(entities), speakers=named)
        if kind == "remove" and before.mentions:
            return remove_mention(before, rng.choice(sorted(before.mentions, key=str)).span)
        if kind == "out" and entities:
            return keep_apart(before, rng.choice(entities), [span], named)
        if kind == "join" and entities:
            return join_entities(before, rng.choice(entities), rng.choice(entities))
        if kind == "decision" and entities:
            return set_decision(before, rng.choice(entities), rng.choice((Masked("Персона 2"), Visible())))
        if kind == "name" and entities:
            return rename(before, rng.choice(entities), rng.choice(("Сосед", "")))
        if kind == "restore":
            return restore(before, [dismissal.span for dismissal in before.dismissals])
        if kind == "dismiss":
            return dismiss(before, [span], rng.choice((Hint.PROOFREADING, Hint.PERSONAL_DATA)))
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
