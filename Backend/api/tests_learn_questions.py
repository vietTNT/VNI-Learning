import random
from datetime import date
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import (
    Card,
    Deck,
    DistractorCache,
    LearnQuestion,
    LearnSession,
    LearnSessionCard,
    LexiconEntry,
    LexiconReading,
    LexiconSense,
    LexiconSnapshot,
    LexiconWrittenForm,
    User,
)
from api.services.learn import answer_matches, build_question, create_learn_session, normalize_answer
from api.services.answer_matching import normalize_answer_key
from api.services.reading_distractors import precompute_card


def install_verified_reading_fixture(card, *, distractor_readings=()):
    snapshot = LexiconSnapshot.objects.filter(is_active=True).first()
    if snapshot is None:
        snapshot = LexiconSnapshot.objects.create(
            source_dictionary=LexiconSnapshot.Source.JMDICT,
            source_version='JMdict-test',
            generated_on=date(2026, 7, 29),
            source_url='https://example.invalid/JMdict',
            checksum_sha256='a' * 64,
            license_name='Creative Commons Attribution-ShareAlike 4.0',
            license_url='https://www.edrdg.org/edrdg/licence.html',
            status=LexiconSnapshot.Status.READY,
            is_active=True,
            downloaded_at=timezone.now(),
            imported_at=timezone.now(),
        )
    fixtures = [
        (card.front_content, card.front_reading, ['n'], 1),
        ('使う', 'つかう', ['v5u'], 1),
        ('学校', 'がっこう', ['n'], 1),
        ('見る', 'みる', ['v1'], 1),
        ('食べる', 'たべる', ['v1'], 1),
    ]
    fixtures.extend(
        (f'\u5019\u88dc{index}', reading, ['n'], 1)
        for index, reading in enumerate(distractor_readings, start=1)
    )
    next_sequence = (
        LexiconEntry.objects.filter(snapshot=snapshot)
        .order_by('-entry_id')
        .values_list('entry_id', flat=True)
        .first()
        or 1000
    )
    for written, reading, part_of_speech, priority in fixtures:
        existing = LexiconWrittenForm.objects.filter(
            entry__snapshot=snapshot,
            normalized_written_form=written,
        ).first()
        if existing:
            continue
        next_sequence += 1
        entry = LexiconEntry.objects.create(
            snapshot=snapshot,
            entry_id=next_sequence,
            part_of_speech=part_of_speech,
            commonness_priority=['ichi1'],
            priority_score=priority,
        )
        LexiconWrittenForm.objects.create(
            entry=entry,
            written_form=written,
            normalized_written_form=written,
            commonness_priority=['ichi1'],
        )
        LexiconReading.objects.create(
            entry=entry,
            reading=reading,
            normalized_reading=reading,
            commonness_priority=['ichi1'],
            mora_count=2 if reading == 'みる' else len(reading),
            is_hiragana=True,
            is_eligible_distractor=True,
            priority_score=priority,
        )


def assign_kanji_reading_fixture(cards, readings, *, prompt='猫'):
    """Give the queued card a Kanji prompt and each supplied card a reading."""
    for index, (card, reading) in enumerate(zip(cards, readings)):
        update_fields = ['front_reading']
        card.front_reading = reading
        if index == 0:
            card.front_content = prompt
            update_fields.append('front_content')
        card.save(update_fields=update_fields)


@override_settings(LEARN_AI_READING_DISTRACTORS_ENABLED=False)
class LearnQuestionEngineTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='question-user', password='test-password')
        self.deck = Deck.objects.create(
            user=self.user,
            title='Languages',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.cards = [
            Card.objects.create(deck=self.deck, front_content=front, back_content=back)
            for front, back in [
                ('cat', 'mèo'), ('dog', 'chó'), ('bird', 'chim'), ('fish', 'cá'), ('duplicate', 'chó'), ('blank', '   ')
            ]
        ]

    def make_session(self, *, direction='front_to_back', question_types=None, card_count=4):
        session = LearnSession.objects.create(
            user=self.user,
            deck=self.deck,
            scope='all',
            direction=direction,
            enabled_question_types=question_types or ['multiple_choice', 'written'],
            total_cards=card_count,
        )
        LearnSessionCard.objects.bulk_create(
            LearnSessionCard(session=session, card=card, queue_position=index)
            for index, card in enumerate(self.cards[:card_count])
        )
        return session

    def test_multiple_choice_has_unique_non_empty_choices_and_seeded_order(self):
        first = build_question(self.make_session(), rng=random.Random(7))
        second = build_question(self.make_session(), rng=random.Random(7))

        self.assertEqual(first.question_type, 'multiple_choice')
        self.assertEqual(first.choices, second.choices)
        self.assertEqual(len(first.choices), 4)
        self.assertEqual(len({choice['text'] for choice in first.choices}), 4)
        self.assertTrue(all(choice['text'].strip() for choice in first.choices))
        self.assertEqual(sum(choice['card_id'] == self.cards[0].pk for choice in first.choices), 1)

    def test_correct_answer_position_varies_between_question_snapshots(self):
        correct_positions = set()

        for seed in range(8):
            question = build_question(self.make_session(), rng=random.Random(seed))
            correct_positions.add(next(
                index
                for index, choice in enumerate(question.choices)
                if choice['card_id'] == question.card_id
            ))

        self.assertGreater(len(correct_positions), 1)

    def test_choice_count_for_decks_with_one_two_three_and_four_cards(self):
        expected = {1: ('written', 0), 2: ('multiple_choice', 2), 3: ('multiple_choice', 3), 4: ('multiple_choice', 4)}
        for count, (question_type, choices) in expected.items():
            with self.subTest(count=count):
                question = build_question(self.make_session(card_count=count), rng=random.Random(1))
                self.assertEqual(question.question_type, question_type)
                self.assertEqual(len(question.choices), choices)

    def test_duplicate_and_blank_distractors_are_excluded(self):
        session = self.make_session(card_count=6)
        session.session_cards.filter(card=self.cards[0]).update(queue_position=100)
        question = build_question(session, rng=random.Random(2))

        texts = [choice['text'] for choice in question.choices]
        self.assertEqual(texts.count('chó'), 1)
        self.assertNotIn('   ', texts)

    def test_front_back_reverse_and_mixed_direction(self):
        front = build_question(self.make_session(direction='front_to_back'), rng=random.Random(1))
        reverse = build_question(self.make_session(direction='back_to_front'), rng=random.Random(1))
        mixed = build_question(self.make_session(direction='mixed'), rng=random.Random(1))

        self.assertEqual((front.prompt_snapshot, front.correct_answer_snapshot), ('cat', 'mèo'))
        self.assertEqual((reverse.prompt_snapshot, reverse.correct_answer_snapshot), ('mèo', 'cat'))
        self.assertIn(mixed.direction, ('front_to_back', 'back_to_front'))

    def test_example_is_snapshotted_and_target_word_is_hidden(self):
        self.cards[0].front_content = '潰す'
        self.cards[0].example_sentence = '箱を潰す。'
        self.cards[0].example_translation = 'Làm bẹp cái hộp.'
        self.cards[0].save(update_fields=['front_content', 'example_sentence', 'example_translation'])

        front = build_question(self.make_session(direction='front_to_back'), rng=random.Random(1))
        reverse = build_question(self.make_session(direction='back_to_front'), rng=random.Random(1))

        self.assertEqual(front.example_snapshot, '箱を____。')
        self.assertEqual(reverse.example_snapshot, 'Làm bẹp cái hộp.')

    def test_written_normalization_preserves_vietnamese_and_japanese_characters(self):
        self.assertEqual(normalize_answer('  MÈO\t con  '), 'mèo con')
        self.assertNotEqual(normalize_answer('mèo'), normalize_answer('meo'))
        self.assertEqual(normalize_answer('  ネコ  '), 'ネコ')
        self.assertNotEqual(normalize_answer('ネコ'), normalize_answer('ねこ'))
        self.assertEqual(normalize_answer('ＡＢＣ'), 'abc')


    def test_written_meaning_accepts_any_listed_vietnamese_meaning(self):
        question = LearnQuestion(
            question_type=LearnQuestion.QuestionType.WRITTEN,
            direction=LearnSession.Direction.FRONT_TO_BACK,
            correct_answer_snapshot='Lõm - Buồn, suy sụp',
        )

        self.assertTrue(answer_matches(question, 'buồn'))
        self.assertTrue(answer_matches(question, 'buồn,'))
        self.assertTrue(answer_matches(question, 'SUY SỤP'))
        self.assertTrue(answer_matches(question, 'Lõm - Buồn, suy sụp'))
        self.assertFalse(answer_matches(question, 'vui'))

        question.correct_answer_snapshot = 'Đổ (nước v.v....)'
        self.assertTrue(answer_matches(question, 'đổ'))

    def test_reading_question_asks_for_hiragana_from_kanji(self):
        self.cards[0].front_content = '\u6f70\u3059'
        self.cards[0].front_reading = '\u3064\u3076\u3059'
        self.cards[0].save(update_fields=['front_content', 'front_reading'])
        install_verified_reading_fixture(self.cards[0])
        session = self.make_session(question_types=['reading'])

        question = build_question(session, rng=random.Random(1))

        self.assertEqual(question.question_type, LearnQuestion.QuestionType.READING)
        self.assertEqual(question.prompt_snapshot, '\u6f70\u3059')
        self.assertEqual(question.correct_answer_snapshot, '\u3064\u3076\u3059')
        self.assertEqual(question.choices, [])

    def test_katakana_vocabulary_never_uses_or_falls_back_from_reading_types(self):
        for card, (word, reading, meaning) in zip(self.cards[:4], [
            ('\u30a2\u30af\u30bb\u30f3\u30c8', '\u3042\u304f\u305b\u3093\u3068', 'd\u1ea5u nh\u1ea5n'),
            ('\u30c6\u30b9\u30c8', '\u3066\u3059\u3068', 'b\u00e0i ki\u1ec3m tra'),
            ('\u30d0\u30b9', '\u3070\u3059', 'xe bu\u00fdt'),
            ('\u30b3\u30fc\u30d2\u30fc', '\u3053\u30fc\u3072\u30fc', 'c\u00e0 ph\u00ea'),
        ]):
            card.front_content = word
            card.front_reading = reading
            card.back_content = meaning
            card.save(update_fields=['front_content', 'front_reading', 'back_content'])

        question = build_question(
            self.make_session(question_types=[
                'reading', 'reading_multiple_choice', 'reading_to_kanji',
            ]),
            rng=random.Random(1),
        )

        self.assertIsNone(question)
        self.assertFalse(LearnQuestion.objects.filter(session__deck=self.deck).exists())

    def test_reading_to_kanji_without_precomputed_pool_falls_back_to_written(self):
        fixtures = [
            ('椅子', 'いす'),
            ('眼鏡', 'めがね'),
            ('学校', 'がっこう'),
            ('時計', 'とけい'),
        ]
        for card, (written, reading) in zip(self.cards[:4], fixtures):
            card.front_content = written
            card.front_reading = reading
            card.save(update_fields=['front_content', 'front_reading'])

        question = build_question(
            self.make_session(question_types=['reading_to_kanji']),
            rng=random.Random(7),
        )

        self.assertEqual(question.question_type, LearnQuestion.QuestionType.WRITTEN)
        self.assertEqual(question.prompt_snapshot, 'いす')
        self.assertEqual(question.correct_answer_snapshot, '椅子')
        self.assertEqual(question.choices, [])
        self.assertEqual(question.ambiguity_mode, 'fallback_written_kanji')

    def test_reading_to_kanji_is_not_created_without_three_safe_distractors(self):
        fixtures = [('椅子', 'いす'), ('眼鏡', 'めがね'), ('plain', 'ぷれいん')]
        for card, (written, reading) in zip(self.cards[:3], fixtures):
            card.front_content = written
            card.front_reading = reading
            card.save(update_fields=['front_content', 'front_reading'])

        question = build_question(
            self.make_session(question_types=['reading_to_kanji'], card_count=3),
            rng=random.Random(2),
        )

        self.assertNotEqual(question.question_type, LearnQuestion.QuestionType.READING_TO_KANJI)
        self.assertEqual(question.choices, [])

    def test_reading_to_kanji_rejects_ambiguous_same_reading_answers(self):
        fixtures = [
            ('生', 'せい'),
            ('性', 'せい'),
            ('学校', 'がっこう'),
            ('時計', 'とけい'),
        ]
        for card, (written, reading) in zip(self.cards[:4], fixtures):
            card.front_content = written
            card.front_reading = reading
            card.save(update_fields=['front_content', 'front_reading'])

        question = build_question(
            self.make_session(question_types=['reading_to_kanji']),
            rng=random.Random(2),
        )

        self.assertNotEqual(question.question_type, LearnQuestion.QuestionType.READING_TO_KANJI)
        self.assertEqual(question.choices, [])

    def test_reading_to_kanji_requires_a_japanese_deck(self):
        self.deck.front_lang = 'English'
        self.deck.save(update_fields=['front_lang'])
        for card, (written, reading) in zip(
            self.cards[:4],
            [('椅子', 'いす'), ('眼鏡', 'めがね'), ('学校', 'がっこう'), ('時計', 'とけい')],
        ):
            card.front_content = written
            card.front_reading = reading
            card.save(update_fields=['front_content', 'front_reading'])

        question = build_question(
            self.make_session(question_types=['reading_to_kanji']),
            rng=random.Random(2),
        )

        self.assertIsNone(question)

    def test_reverse_written_vocabulary_accepts_kanji_or_full_reading(self):
        self.cards[0].front_content = '根せる'
        self.cards[0].front_reading = 'ねせる'
        self.cards[0].back_content = 'Lõm - Buồn, suy sụp'
        self.cards[0].save(update_fields=['front_content', 'front_reading', 'back_content'])
        question = build_question(
            self.make_session(direction='back_to_front', question_types=['written']),
            rng=random.Random(1),
        )

        self.assertTrue(answer_matches(question, '根せる'))
        self.assertTrue(answer_matches(question, 'ねせる'))
        self.assertFalse(answer_matches(question, 'ねせ'))

    def test_reading_multiple_choice_uses_four_unique_hiragana_choices(self):
        readings = ['ねこ', 'へこ', 'せこ', 'れこ']
        assign_kanji_reading_fixture(self.cards[:4], readings)
        install_verified_reading_fixture(
            self.cards[0],
            distractor_readings=readings[1:],
        )
        result = precompute_card(self.cards[0], force=True)
        self.assertTrue(result.ready, result.error)

        question = build_question(
            self.make_session(question_types=['reading_multiple_choice']),
            rng=random.Random(3),
        )

        self.assertEqual(question.question_type, LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE)
        self.assertEqual(question.prompt_snapshot, self.cards[0].front_content)
        self.assertEqual(question.correct_answer_snapshot, readings[0])
        self.assertEqual(len(question.choices), 4)
        self.assertEqual(len({
            normalize_answer_key(choice['text'], normalize_kana=True)
            for choice in question.choices
        }), 4)
        self.assertIn(readings[0], {choice['text'] for choice in question.choices})
        self.assertEqual(
            sum(choice['card_id'] == self.cards[0].pk for choice in question.choices),
            1,
        )

    def test_reading_multiple_choice_moves_the_correct_reading_between_positions(self):
        readings = ['ねこ', 'へこ', 'せこ', 'れこ']
        assign_kanji_reading_fixture(self.cards[:4], readings)
        install_verified_reading_fixture(
            self.cards[0],
            distractor_readings=readings[1:],
        )
        precompute_card(self.cards[0], force=True)
        correct_positions = set()

        for seed in range(8):
            question = build_question(
                self.make_session(question_types=['reading_multiple_choice']),
                rng=random.Random(seed),
            )
            correct_positions.add(next(
                index
                for index, choice in enumerate(question.choices)
                if choice['card_id'] == question.card_id
            ))

        self.assertGreater(len(correct_positions), 1)

    @override_settings(LEARN_AI_READING_DISTRACTORS_ENABLED=True)
    @patch('api.ai.ollama_provider.OllamaProvider.generate_distractors')
    def test_reading_multiple_choice_never_calls_ollama_at_runtime(self, generate_distractors):
        readings = ['ひく', 'しく', 'みく', 'にく']
        assign_kanji_reading_fixture(self.cards[:4], readings, prompt='引く')
        generate_distractors.return_value = [
            {'text': 'しく', 'confidence': 0.95},
            {'text': 'みく', 'confidence': 0.9},
            {'text': 'にく', 'confidence': 0.9},
            {'text': 'invalid', 'confidence': 1},
        ]
        install_verified_reading_fixture(
            self.cards[0],
            distractor_readings=readings[1:],
        )
        precompute_card(self.cards[0], force=True)

        question = build_question(
            self.make_session(question_types=['reading_multiple_choice']),
            rng=random.Random(3),
        )

        self.assertTrue(settings.LEARN_AI_READING_DISTRACTORS_ENABLED)
        generate_distractors.assert_not_called()
        self.assertEqual(question.question_type, LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE)
        self.assertIn('ひく', {choice['text'] for choice in question.choices})
        self.assertEqual(sum(choice['card_id'] < 0 for choice in question.choices), 3)

    @override_settings(LEARN_AI_READING_DISTRACTORS_ENABLED=True)
    @patch('api.ai.ollama_provider.OllamaProvider.generate_distractors')
    def test_session_and_question_creation_do_not_call_ai(self, generate_distractors):
        assign_kanji_reading_fixture(
            self.cards[:4],
            ('ひく', 'しく', 'みく', 'にく'),
            prompt='引く',
        )
        generate_distractors.return_value = [
            {'text': 'しく', 'confidence': 0.95},
            {'text': 'みく', 'confidence': 0.9},
            {'text': 'にく', 'confidence': 0.9},
        ]

        session = create_learn_session(
            user=self.user,
            deck=self.deck,
            options={
                'scope': 'all', 'direction': 'front_to_back',
                'question_types': ['reading_multiple_choice'], 'limit': 4,
            },
        )

        generate_distractors.assert_not_called()
        self.assertEqual(DistractorCache.objects.filter(card__in=self.cards[:4]).count(), 0)

        install_verified_reading_fixture(
            self.cards[0],
            distractor_readings=('\u3057\u304f', '\u307f\u304f', '\u306b\u304f'),
        )
        precompute_card(self.cards[0], force=True)
        question = build_question(session, rng=random.Random(3))

        self.assertEqual(question.question_type, LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE)
        generate_distractors.assert_not_called()
        self.assertEqual(DistractorCache.objects.filter(card=self.cards[0]).count(), 0)

    def test_reading_multiple_choice_uses_rule_pool_for_small_decks(self):
        assign_kanji_reading_fixture(self.cards[:1], ['ねこ'])
        install_verified_reading_fixture(self.cards[0])

        question = build_question(
            self.make_session(question_types=['reading_multiple_choice'], card_count=1),
            rng=random.Random(3),
        )

        self.assertEqual(
            question.question_type,
            LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
        )
        self.assertEqual(question.correct_answer_snapshot, 'ねこ')
        self.assertEqual(len(question.choices), 4)
        self.assertEqual(
            sum(choice['text'] == 'ねこ' for choice in question.choices),
            1,
        )


@override_settings(LEARN_AI_READING_DISTRACTORS_ENABLED=False)
class LearnQuestionApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='api-question-user', password='test-password')
        self.other = User.objects.create_user(username='api-question-other', password='test-password')
        self.deck = Deck.objects.create(
            user=self.user,
            title='API deck',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.cards = [
            Card.objects.create(deck=self.deck, front_content=f'front-{index}', back_content=f'back-{index}')
            for index in range(4)
        ]
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def create_session(self, question_types):
        response = self.client.post(
            f'/api/decks/{self.deck.pk}/learn-sessions/',
            {'scope': 'all', 'direction': 'front_to_back', 'question_types': question_types, 'limit': 'all'},
            format='json',
        )
        return response.data['id']

    def test_question_payload_does_not_leak_correct_answer(self):
        session_id = self.create_session(['multiple_choice'])
        response = self.client.get(f'/api/learn-sessions/{session_id}/question/')

        self.assertEqual(response.status_code, 200)
        forbidden = {
            'correct_answer',
            'correct_answer_snapshot',
            'correct_choice_id',
            'accepted_choice_ids',
        }
        self.assertFalse(forbidden & set(response.data))
        self.assertTrue(
            all('_candidate_id' not in choice for choice in response.data['choices'])
        )
        stored = LearnQuestion.objects.get(pk=response.data['id'])
        self.assertTrue(all('choice_id' in choice for choice in response.data['choices']))
        self.assertTrue(all('card_id' not in choice for choice in response.data['choices']))
        self.assertTrue(all('card_id' in choice for choice in stored.choices))

        session_response = self.client.get(f'/api/learn-sessions/{session_id}/')
        self.assertEqual(session_response.status_code, 200)
        self.assertFalse(forbidden & set(session_response.data))

    def test_invalid_answer_requests_and_foreign_sessions_never_return_answer_metadata(self):
        session_id = self.create_session(['multiple_choice'])
        question = self.client.get(f'/api/learn-sessions/{session_id}/question/').data
        forbidden = {
            'correct_answer',
            'correct_answer_snapshot',
            'correct_choice_id',
            'accepted_choice_ids',
        }

        invalid_payloads = [
            {'question_id': question['id']},
            {'question_id': question['id'], 'selected_card_id': 999999},
            {'question_id': 'not-an-id', 'selected_card_id': 1},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                response = self.client.post(
                    f'/api/learn-sessions/{session_id}/answer/', payload, format='json',
                )
                self.assertEqual(response.status_code, 400)
                self.assertFalse(forbidden & set(response.data))

        other_client = APIClient()
        other_client.force_authenticate(self.other)
        foreign = other_client.post(
            f'/api/learn-sessions/{session_id}/answer/',
            {'question_id': question['id'], 'selected_card_id': 1},
            format='json',
        )
        self.assertEqual(foreign.status_code, 404)
        self.assertFalse(forbidden & set(foreign.data))

        other_session_id = self.create_session(['multiple_choice'])
        wrong_session = self.client.post(
            f'/api/learn-sessions/{other_session_id}/answer/',
            {'question_id': question['id'], 'selected_card_id': 1},
            format='json',
        )
        self.assertEqual(wrong_session.status_code, 404)
        self.assertFalse(forbidden & set(wrong_session.data))

    def test_only_successful_finalized_answer_returns_feedback_and_replay_cannot_change_score(self):
        session_id = self.create_session(['multiple_choice'])
        question_payload = self.client.get(f'/api/learn-sessions/{session_id}/question/').data
        question = LearnQuestion.objects.get(pk=question_payload['id'])
        correct_choice_id = next(
            choice['choice_id'] for choice in question_payload['choices']
            if choice['text'] == question.correct_answer_snapshot
        )

        accepted = self.client.post(
            f'/api/learn-sessions/{session_id}/answer/',
            {'question_id': question.pk, 'selected_choice_id': correct_choice_id},
            format='json',
        )
        self.assertEqual(accepted.status_code, 200)
        self.assertTrue(accepted.data['is_correct'])
        self.assertEqual(accepted.data['correct_answer'], question.correct_answer_snapshot)
        self.assertEqual(accepted.data['correct_choice_id'], correct_choice_id)

        answer_count = LearnQuestion.objects.filter(
            session_id=session_id,
            status=LearnQuestion.Status.ANSWERED,
        ).count()
        replay = self.client.post(
            f'/api/learn-sessions/{session_id}/answer/',
            {'question_id': question.pk, 'selected_choice_id': next(
                choice['choice_id'] for choice in question_payload['choices']
                if choice['choice_id'] != correct_choice_id
            )},
            format='json',
        )
        question.refresh_from_db()
        self.assertEqual(replay.status_code, 409)
        self.assertEqual(set(replay.data), {'detail'})
        self.assertEqual(question.is_correct, True)
        self.assertEqual(
            LearnQuestion.objects.filter(
                session_id=session_id,
                status=LearnQuestion.Status.ANSWERED,
            ).count(),
            answer_count,
        )

    def test_correct_and_incorrect_multiple_choice_are_graded_by_backend(self):
        session_id = self.create_session(['multiple_choice'])
        question = self.client.get(f'/api/learn-sessions/{session_id}/question/').data
        stored = LearnQuestion.objects.get(pk=question['id'])
        correct_choice_id = next(
            choice['choice_id'] for choice in question['choices']
            if choice['text'] == stored.correct_answer_snapshot
        )

        correct = self.client.post(
            f'/api/learn-sessions/{session_id}/answer/',
            {'question_id': stored.pk, 'selected_choice_id': correct_choice_id},
            format='json',
        )
        self.assertEqual(correct.status_code, 200)
        self.assertTrue(correct.data['is_correct'])
        self.assertEqual(correct.data['correct_answer'], stored.correct_answer_snapshot)
        self.assertEqual(correct.data['session']['correct_answers'], 1)
        self.assertEqual(correct.data['session']['current_streak'], 1)
        self.assertEqual(correct.data['session']['mastered_cards'], 0)

        next_question = self.client.get(f'/api/learn-sessions/{session_id}/question/').data
        next_stored = LearnQuestion.objects.get(pk=next_question['id'])
        wrong_choice_id = next(
            choice['choice_id'] for choice in next_question['choices']
            if choice['text'] != next_stored.correct_answer_snapshot
        )
        incorrect = self.client.post(
            f'/api/learn-sessions/{session_id}/answer/',
            {'question_id': next_stored.pk, 'selected_choice_id': wrong_choice_id},
            format='json',
        )
        self.assertFalse(incorrect.data['is_correct'])
        self.assertEqual(incorrect.data['session']['correct_answers'], 1)
        self.assertEqual(incorrect.data['session']['current_streak'], 0)

    def test_reading_multiple_choice_is_graded_by_selected_card(self):
        assign_kanji_reading_fixture(
            self.cards,
            ['ねこ', 'へこ', 'せこ', 'れこ'],
        )
        install_verified_reading_fixture(
            self.cards[0],
            distractor_readings=('\u3078\u3053', '\u305b\u3053', '\u308c\u3053'),
        )
        precompute_card(self.cards[0], force=True)
        session_id = self.create_session(['reading_multiple_choice'])
        question = self.client.get(f'/api/learn-sessions/{session_id}/question/').data
        stored = LearnQuestion.objects.get(pk=question['id'])
        correct_choice_id = next(
            choice['choice_id'] for choice in question['choices']
            if choice['text'] == stored.correct_answer_snapshot
        )

        response = self.client.post(
            f'/api/learn-sessions/{session_id}/answer/',
            {'question_id': stored.pk, 'selected_choice_id': correct_choice_id},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['is_correct'])
        self.assertEqual(response.data['correct_answer'], 'ねこ')

    def test_multi_reading_question_exposes_hint_but_not_internal_readings(self):
        assign_kanji_reading_fixture(
            self.cards,
            ['つぐ', 'ぬぐ', 'すぐ', 'ふぐ'],
            prompt='注ぐ',
        )
        self.cards[0].back_content = 'target meaning'
        self.cards[0].save(update_fields=['back_content'])
        install_verified_reading_fixture(
            self.cards[0],
            distractor_readings=('ぬぐ', 'すぐ', 'ふぐ'),
        )
        target_entry = LexiconWrittenForm.objects.get(
            entry__snapshot__is_active=True,
            normalized_written_form='注ぐ',
        ).entry
        LexiconSense.objects.create(
            entry=target_entry,
            sense_index=0,
            glosses=['target meaning'],
            restricted_readings=['つぐ'],
        )
        LexiconReading.objects.create(
            entry=target_entry,
            reading='そそぐ',
            normalized_reading='そそぐ',
            mora_count=3,
            is_hiragana=True,
            is_eligible_distractor=True,
            priority_score=0,
        )
        result = precompute_card(self.cards[0], force=True)
        self.assertTrue(result.ready, result.error)

        session_id = self.create_session(['reading_multiple_choice'])
        response = self.client.get(f'/api/learn-sessions/{session_id}/question/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['question_type'], 'reading_multiple_choice')
        self.assertEqual(response.data['hint_snapshot'], 'target meaning')
        self.assertTrue(response.data['hint_required'])
        self.assertEqual(response.data['ambiguity_mode'], 'meaning_disambiguated')
        forbidden = {
            'correct_answer', 'correct_answer_snapshot', 'correct_reading',
            'correct_choice_id', 'valid_readings', 'valid_target_readings',
            'alternate_readings', 'alternate_valid_readings',
            'accepted_readings', 'accepted_orthographies',
        }
        self.assertFalse(forbidden & set(response.data))
        self.assertTrue(all(
            not any(key.startswith('_') for key in choice)
            for choice in response.data['choices']
        ))
        stored = LearnQuestion.objects.get(pk=response.data['id'])
        self.assertEqual(set(stored.accepted_orthographies), {'つぐ', 'そそぐ'})
        self.assertEqual(
            {choice['text'] for choice in response.data['choices']}
            & {'つぐ', 'そそぐ'},
            {'つぐ'},
        )

    def test_reading_to_kanji_without_pool_is_graded_as_written_fallback(self):
        for card, (written, reading) in zip(
            self.cards,
            [('椅子', 'いす'), ('眼鏡', 'めがね'), ('学校', 'がっこう'), ('時計', 'とけい')],
        ):
            card.front_content = written
            card.front_reading = reading
            card.save(update_fields=['front_content', 'front_reading'])
        session_id = self.create_session(['reading_to_kanji'])
        question = self.client.get(f'/api/learn-sessions/{session_id}/question/').data
        stored = LearnQuestion.objects.get(pk=question['id'])

        response = self.client.post(
            f'/api/learn-sessions/{session_id}/answer/',
            {
                'question_id': stored.pk,
                'answer': stored.correct_answer_snapshot,
            },
            format='json',
        )

        self.assertIn(question['prompt_snapshot'], {'いす', 'めがね', 'がっこう', 'とけい'})
        self.assertEqual(question['choices'], [])
        self.assertTrue(response.data['is_correct'])
        self.assertEqual(response.data['correct_answer'], stored.correct_answer_snapshot)

    def test_written_answer_unicode_skip_and_duplicate_submission(self):
        for card in self.cards:
            card.back_content = 'Mèo con'
            card.save(update_fields=['back_content'])
        session_id = self.create_session(['written'])
        question = self.client.get(f'/api/learn-sessions/{session_id}/question/').data

        answer = self.client.post(
            f'/api/learn-sessions/{session_id}/answer/',
            {'question_id': question['id'], 'answer': '  mèo   CON '},
            format='json',
        )
        self.assertTrue(answer.data['is_correct'])
        duplicate = self.client.post(
            f'/api/learn-sessions/{session_id}/answer/',
            {'question_id': question['id'], 'answer': 'Mèo con'},
            format='json',
        )
        self.assertEqual(duplicate.status_code, 409)

        next_question = self.client.get(f'/api/learn-sessions/{session_id}/question/').data
        next_stored = LearnQuestion.objects.get(pk=next_question['id'])
        skipped = self.client.post(f'/api/learn-sessions/{session_id}/skip/', {}, format='json')
        self.assertEqual(skipped.data['question_id'], next_question['id'])
        self.assertFalse(skipped.data['is_correct'])
        self.assertEqual(skipped.data['correct_answer'], next_stored.correct_answer_snapshot)

    def test_other_user_cannot_read_or_answer_question(self):
        session_id = self.create_session(['written'])
        question_id = self.client.get(f'/api/learn-sessions/{session_id}/question/').data['id']
        other_client = APIClient()
        other_client.force_authenticate(self.other)

        self.assertEqual(other_client.get(f'/api/learn-sessions/{session_id}/question/').status_code, 404)
        self.assertEqual(
            other_client.post(
                f'/api/learn-sessions/{session_id}/answer/',
                {'question_id': question_id, 'answer': 'back-0'},
                format='json',
            ).status_code,
            404,
        )
