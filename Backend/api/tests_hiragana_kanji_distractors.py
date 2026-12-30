import io
import json
import random
from pathlib import Path
from unittest import mock

import requests
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from api.models import (
    Card,
    Deck,
    HiraganaKanjiDistractorCandidate,
    HiraganaKanjiDistractorSet,
    LearnQuestion,
    LearnSession,
    LearnSessionCard,
    LexiconEntry,
    LexiconReading,
    LexiconSense,
    LexiconWrittenForm,
    ReadingDistractorSet,
    User,
)
from api.serializers import LearnQuestionSerializer
from api.services.distractor_pool_audit import _reverse_violations
from api.services.distractor_resolver import resolve_reading_to_kanji_choices
from api.services.hiragana_kanji_distractors import (
    BLOCKED_DISPLAY_USAGE_LABELS,
    _candidate_pool,
    _has_target_relative_quality,
    _rank_candidate,
    _validate_candidate,
    clear_precompute_caches,
    get_prepared_choices,
    import_validated_candidate,
    is_display_safe_written_form,
    normalized_written_hash,
    orthography_structure,
    precompute_card,
    resolve_target,
)
from api.services.learn import build_question, grade_question
from api.services.lexicon import active_jmdict_snapshot, normalize_reading
from api.services.reading_distractors import READING_VALIDATION_VERSION
from api.services.remote_provider_gate import RemoteProviderGate


FIXTURE = Path(__file__).resolve().parent / 'testdata' / 'jmdict_tiny.xml'


def import_fixture():
    call_command(
        'import_jmdict',
        str(FIXTURE),
        source_url='https://example.test/JMdict',
        stdout=io.StringIO(),
    )


@override_settings(HIRAGANA_KANJI_DISTRACTOR_POOL_TARGET=8)
class HiraganaKanjiDistractorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        import_fixture()
        cls.user = User.objects.create_user(username='owner', password='pw')
        cls.other_user = User.objects.create_user(username='other', password='pw')
        cls.deck = Deck.objects.create(
            user=cls.user,
            title='Japanese',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        cls.other_deck = Deck.objects.create(
            user=cls.other_user,
            title='Private other deck',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        cls.chair = Card.objects.create(
            deck=cls.deck,
            front_content='椅子',
            front_reading='いす',
            back_content='cái ghế',
        )
        cls.school = Card.objects.create(
            deck=cls.deck,
            front_content='学校',
            front_reading='がっこう',
            back_content='trường học',
        )
        cls.study = Card.objects.create(
            deck=cls.deck,
            front_content='勉強',
            front_reading='べんきょう',
            back_content='học',
        )
        cls.eat = Card.objects.create(
            deck=cls.deck,
            front_content='食べる',
            front_reading='たべる',
            back_content='ăn',
        )
        cls.private_card = Card.objects.create(
            deck=cls.other_deck,
            front_content='見る',
            front_reading='みる',
            back_content='xem',
        )

    def make_session(self, card=None):
        card = card or self.chair
        session = LearnSession.objects.create(
            user=self.user,
            deck=self.deck,
            scope=LearnSession.Scope.ALL,
            direction=LearnSession.Direction.FRONT_TO_BACK,
            enabled_question_types=[LearnQuestion.QuestionType.READING_TO_KANJI],
            total_cards=1,
        )
        LearnSessionCard.objects.create(session=session, card=card, queue_position=0)
        return session

    def make_lexicon_candidate(
        self,
        *,
        entry_id,
        written,
        reading,
        usage_labels=None,
    ):
        target, error = resolve_target(self.chair)
        self.assertEqual(error, '')
        snapshot = target.entry.snapshot
        entry = LexiconEntry.objects.create(
            snapshot=snapshot,
            entry_id=entry_id,
            part_of_speech=['n'],
            priority_score=1,
        )
        LexiconReading.objects.create(
            entry=entry,
            reading=reading,
            normalized_reading=normalize_reading(reading),
            mora_count=0,
            is_hiragana=True,
            is_eligible_distractor=True,
            priority_score=1,
        )
        return LexiconWrittenForm.objects.create(
            entry=entry,
            written_form=written,
            normalized_written_form=written,
            usage_labels=usage_labels or [],
        )

    def test_display_safe_written_form_blocks_each_frozen_usage_label(self):
        for index, label in enumerate(('rK', 'sK', 'io', 'iK', 'oK')):
            with self.subTest(label=label):
                written = self.make_lexicon_candidate(
                    entry_id=919000 + index,
                    written=f'試験{index}',
                    reading='しけん',
                    usage_labels=[label],
                )
                self.assertFalse(is_display_safe_written_form(written))
        self.assertEqual(
            BLOCKED_DISPLAY_USAGE_LABELS,
            frozenset({'rK', 'sK', 'io', 'iK', 'oK'}),
        )

    def test_display_safe_written_form_rejects_mixed_labels(self):
        written = self.make_lexicon_candidate(
            entry_id=919010,
            written='架空甲',
            reading='かくうこう',
            usage_labels=['common_or_other_label', 'rK'],
        )

        self.assertFalse(is_display_safe_written_form(written))

    def test_display_safe_written_form_accepts_unmarked_unusual_spelling(self):
        written = self.make_lexicon_candidate(
            entry_id=919011,
            written='御試験',
            reading='おしけん',
            usage_labels=['common_or_other_label'],
        )

        self.assertTrue(is_display_safe_written_form(written))

    def test_candidate_validator_rejects_marked_form_by_metadata_not_spelling(self):
        target, error = resolve_target(self.chair)
        self.assertEqual(error, '')
        marked = self.make_lexicon_candidate(
            entry_id=919012,
            written='完全架空語',
            reading='いせ',
            usage_labels=['sK'],
        )

        readings, reason = _validate_candidate(target, marked, seen=set())

        self.assertIsNone(readings)
        self.assertEqual(reason, 'blocked_orthography_usage_label')

    def test_plan15e3_regression_spellings_are_controlled_by_usage_labels(self):
        target, error = resolve_target(self.chair)
        self.assertEqual(error, '')
        fixtures = (
            ('御使', 'sK'),
            ('御田', 'rK'),
            ('如何', 'rK'),
            ('耀く', 'rK'),
            ('目戍る', 'sK'),
            ('熟熟', 'rK'),
            ('泥泥', 'iK'),
        )
        for index, (spelling, label) in enumerate(fixtures):
            with self.subTest(spelling=spelling, label=label):
                written = self.make_lexicon_candidate(
                    entry_id=919020 + index,
                    written=spelling,
                    reading='いせ',
                    usage_labels=[label],
                )
                readings, reason = _validate_candidate(
                    target,
                    written,
                    seen=set(),
                )
                self.assertIsNone(readings)
                self.assertEqual(reason, 'blocked_orthography_usage_label')

    def test_same_deck_candidate_collection_rejects_marked_written_form(self):
        target, error = resolve_target(self.chair)
        self.assertEqual(error, '')
        marked = self.make_lexicon_candidate(
            entry_id=919030,
            written='同組語',
            reading='いせ',
            usage_labels=['rK'],
        )
        with (
            mock.patch(
                'api.services.hiragana_kanji_distractors._deck_evidence',
                return_value=((999, 'いせ', (marked,)),),
            ),
            mock.patch(
                'api.services.hiragana_kanji_distractors._cached_global_written_forms',
                return_value=(),
            ),
        ):
            candidates, rejected = _candidate_pool(
                self.chair,
                target,
                target.entry.snapshot,
                pool_target=8,
            )

        self.assertEqual(candidates, [])
        self.assertEqual(rejected['blocked_orthography_usage_label'], 1)

    def test_global_candidate_collection_rejects_marked_written_form(self):
        target, error = resolve_target(self.chair)
        self.assertEqual(error, '')
        marked = self.make_lexicon_candidate(
            entry_id=919031,
            written='全体語',
            reading='いせ',
            usage_labels=['sK'],
        )
        with (
            mock.patch(
                'api.services.hiragana_kanji_distractors._deck_evidence',
                return_value=(),
            ),
            mock.patch(
                'api.services.hiragana_kanji_distractors._cached_global_written_forms',
                return_value=(marked,),
            ),
        ):
            candidates, rejected = _candidate_pool(
                self.chair,
                target,
                target.entry.snapshot,
                pool_target=8,
            )

        self.assertEqual(candidates, [])
        self.assertEqual(rejected['blocked_orthography_usage_label'], 1)

    def test_blocked_rows_are_removed_before_finite_pool_truncation(self):
        target, error = resolve_target(self.chair)
        self.assertEqual(error, '')
        marked = [
            self.make_lexicon_candidate(
                entry_id=919040 + index,
                written=f'危険{index}',
                reading='いす',
                usage_labels=['rK'],
            )
            for index in range(2)
        ]
        safe = [
            self.make_lexicon_candidate(
                entry_id=919050 + index,
                written=f'安全{index}',
                reading=f'い{index}す',
            )
            for index in range(4)
        ]
        with (
            mock.patch(
                'api.services.hiragana_kanji_distractors._deck_evidence',
                return_value=(),
            ),
            mock.patch(
                'api.services.hiragana_kanji_distractors._cached_global_written_forms',
                return_value=tuple((*marked, *safe)),
            ),
        ):
            candidates, _ = _candidate_pool(
                self.chair,
                target,
                target.entry.snapshot,
                pool_target=3,
            )

        self.assertEqual(len(candidates), 3)
        self.assertTrue(all(
            is_display_safe_written_form(candidate.written_form)
            for candidate in candidates
        ))

    def test_import_validated_candidate_cannot_bypass_display_safety(self):
        marked = self.make_lexicon_candidate(
            entry_id=919060,
            written='輸入語',
            reading='いせ',
            usage_labels=['io'],
        )

        accepted, reason = import_validated_candidate(
            self.chair,
            marked.written_form,
        )

        self.assertFalse(accepted)
        self.assertEqual(reason, 'candidate_not_verified_or_safe')

    def test_import_validated_candidate_cannot_bypass_quality_floor(self):
        weak = self.make_lexicon_candidate(
            entry_id=919061,
            written='裏返',
            reading='うらがえす',
        )
        precompute_card(self.chair, force=True)

        accepted, reason = import_validated_candidate(
            self.chair,
            weak.written_form,
        )

        self.assertFalse(accepted)
        self.assertEqual(reason, 'target_relative_quality_too_low')

    def test_target_form_is_not_invalidated_by_distractor_display_policy(self):
        original_target, original_error = resolve_target(self.chair)
        self.assertEqual(original_error, '')
        target_written = LexiconWrittenForm.objects.get(
            entry=original_target.entry,
            written_form=self.chair.front_content,
        )
        target_written.usage_labels = ['rK']
        target_written.save(update_fields=['usage_labels'])

        target, error = resolve_target(self.chair)

        self.assertIsNotNone(target)
        self.assertEqual(error, '')

    def test_v5_target_relative_candidates_outrank_same_generic_triple(self):
        generic = [
            self.make_lexicon_candidate(
                entry_id=910001 + index,
                written=written,
                reading='ああああ',
            )
            for index, written in enumerate(('一甲', '二乙', '三丙'))
        ]
        target_specific = {
            self.chair.pk: self.make_lexicon_candidate(
                entry_id=910010,
                written='位置',
                reading='いせ',
            ),
            self.school.pk: self.make_lexicon_candidate(
                entry_id=910011,
                written='学工',
                reading='がっこ',
            ),
        }

        winners = []
        for card in (self.chair, self.school):
            target, error = resolve_target(card)
            self.assertEqual(error, '')
            generic_scores = [
                _rank_candidate(
                    target,
                    written,
                    list(written.entry.readings.all()),
                    same_deck=True,
                )[0]
                for written in generic
            ]
            specific = target_specific[card.pk]
            specific_score = _rank_candidate(
                target,
                specific,
                list(specific.entry.readings.all()),
                same_deck=False,
            )[0]
            self.assertGreater(specific_score, max(generic_scores))
            winners.append(specific.entry.entry_id)

        self.assertEqual(winners, [910010, 910011])

    def test_v5_selects_best_applicable_reading_deterministically(self):
        target, error = resolve_target(self.chair)
        self.assertEqual(error, '')
        pouring = LexiconWrittenForm.objects.get(entry__entry_id=1002)
        readings, reason = _validate_candidate(target, pouring, seen=set())
        self.assertEqual(reason, '')

        forward = _rank_candidate(
            target,
            pouring,
            readings,
            same_deck=False,
        )
        reverse = _rank_candidate(
            target,
            pouring,
            list(reversed(readings)),
            same_deck=False,
        )

        self.assertEqual(forward, reverse)
        self.assertEqual(forward[2]['candidate_reading'], 'つぐ')
        self.assertEqual(forward[2]['mora_edit_distance'], 2)
        self.assertIn('reading_edit_distance', forward[2])
        self.assertIn('phonological_similarity', forward[2])

    def test_v5_canonical_reading_respects_written_form_restrictions(self):
        target, error = resolve_target(self.chair)
        self.assertEqual(error, '')
        surface = LexiconWrittenForm.objects.get(
            entry__entry_id=1003,
            written_form='表',
        )
        readings, reason = _validate_candidate(target, surface, seen=set())
        self.assertEqual(reason, '')
        self.assertEqual(
            [normalize_reading(row.reading) for row in readings],
            ['おもて'],
        )
        _, _, features = _rank_candidate(
            target,
            surface,
            readings,
            same_deck=False,
        )
        self.assertEqual(features['candidate_reading'], 'おもて')

    def test_v5_far_only_pool_falls_back_instead_of_filling_bad_choices(self):
        far_rows = tuple(
            LexiconWrittenForm.objects.get(entry__entry_id=entry_id)
            for entry_id in (2007, 2008, 2009)
        )
        with (
            mock.patch(
                'api.services.hiragana_kanji_distractors._deck_evidence',
                return_value=(),
            ),
            mock.patch(
                'api.services.hiragana_kanji_distractors._cached_global_written_forms',
                return_value=far_rows,
            ),
        ):
            result = precompute_card(self.school, force=True, dry_run=True)

        self.assertFalse(result.ready)
        self.assertEqual(result.error, 'insufficient_structural_pool')
        self.assertGreaterEqual(
            result.rejected_reasons.get('target_relative_quality_too_low', 0),
            3,
        )

    def test_v5_full_structure_quality_boundary_limits_mora_distance(self):
        full_structure = {
            'phonological_similarity': 0.2,
            'same_okurigana': True,
            'same_script_pattern': True,
            'same_kanji_count': True,
        }

        self.assertTrue(_has_target_relative_quality({
            **full_structure,
            'mora_edit_distance': 3,
        }))
        self.assertFalse(_has_target_relative_quality({
            **full_structure,
            'mora_edit_distance': 4,
        }))

    def test_v5_two_good_candidates_and_weak_structural_third_fall_back(self):
        candidates = tuple(
            self.make_lexicon_candidate(
                entry_id=920000 + index,
                written=written,
                reading=reading,
            )
            for index, (written, reading) in enumerate((
                ('格好', 'かっこう'),
                ('楽勝', 'がっこ'),
                ('裏返', 'うらがえす'),
            ))
        )
        target, error = resolve_target(self.school)
        self.assertEqual(error, '')
        quality = [
            _has_target_relative_quality(_rank_candidate(
                target,
                candidate,
                list(candidate.entry.readings.all()),
                same_deck=False,
            )[2])
            for candidate in candidates
        ]
        self.assertEqual(quality, [True, True, False])
        with (
            mock.patch(
                'api.services.hiragana_kanji_distractors._deck_evidence',
                return_value=(),
            ),
            mock.patch(
                'api.services.hiragana_kanji_distractors._cached_global_written_forms',
                return_value=candidates,
            ),
        ):
            result = precompute_card(self.school, force=True, dry_run=True)

        self.assertFalse(result.ready)
        self.assertEqual(result.error, 'insufficient_structural_pool')
        self.assertGreaterEqual(
            result.rejected_reasons.get('target_relative_quality_too_low', 0),
            1,
        )

    def test_import_retains_senses_and_kana_normalization(self):
        self.assertGreater(LexiconSense.objects.count(), 0)
        self.assertEqual(normalize_reading(' イス '), 'いす')
        sense = LexiconSense.objects.get(entry__entry_id=2007)
        self.assertIn('nature', sense.glosses)

    def test_unique_reading_precomputes_more_than_three_verified_candidates(self):
        result = precompute_card(self.chair, force=True)

        self.assertTrue(result.ready)
        self.assertEqual(result.ambiguity_mode, 'reading_unique')
        self.assertGreaterEqual(result.candidate_count, 3)
        prepared = HiraganaKanjiDistractorSet.objects.get(card=self.chair)
        rows = prepared.candidates.filter(validation_status='accepted')
        self.assertEqual(rows.count(), result.candidate_count)
        self.assertTrue(all(row.lexicon_written_form_id for row in rows))
        self.assertTrue(all(
            row.rank_features['quality_floor_pass'] is True
            and row.rank_features['quality_floor_reason']
            for row in rows
        ))
        self.assertFalse(rows.filter(source_card=self.private_card).exists())
        self.assertFalse(rows.filter(display_text='椅子').exists())

    def test_non_japanese_deck_is_ineligible(self):
        deck = Deck.objects.create(
            user=self.user,
            title='English',
            front_lang='English',
            back_lang='Vietnamese',
        )
        card = Card.objects.create(
            deck=deck,
            front_content='椅子',
            front_reading='いす',
            back_content='chair',
        )
        result = precompute_card(card, force=True)
        self.assertFalse(result.ready)
        self.assertEqual(result.error, 'ineligible_target')

    def test_runtime_builds_exactly_four_opaque_choices_and_no_fake_cards(self):
        precompute_card(self.chair, force=True)
        card_count = Card.objects.count()

        with (
            mock.patch('requests.sessions.Session.request') as network,
            mock.patch('api.ai.service.generate_flashcards') as ai,
        ):
            question = build_question(self.make_session(), rng=random.Random(7))

        self.assertEqual(question.question_type, 'reading_to_kanji')
        self.assertEqual(question.prompt_snapshot, 'いす')
        self.assertEqual(question.correct_answer_snapshot, '椅子')
        self.assertEqual(len(question.choices), 4)
        self.assertEqual(len({choice['choice_id'] for choice in question.choices}), 4)
        self.assertEqual(len({choice['text'] for choice in question.choices}), 4)
        self.assertNotIn('card_id', question.choices[0])
        self.assertEqual(question.accepted_choice_ids, [question.correct_choice_id])
        self.assertEqual(Card.objects.count(), card_count)
        network.assert_not_called()
        ai.assert_not_called()

    def test_allow_ai_true_cannot_enable_remote_hiragana_to_kanji_fallback(self):
        session = self.make_session()

        with (
            mock.patch('requests.sessions.Session.request') as network,
            mock.patch('api.ai.service.get_provider') as get_provider,
        ):
            snapshot = resolve_reading_to_kanji_choices(
                session,
                self.chair,
                rng=random.Random(7),
                allow_ai=True,
            )

        self.assertIsNotNone(snapshot)
        self.assertEqual(len(snapshot['choices']), 4)
        network.assert_not_called()
        get_provider.assert_not_called()

    def test_backend_grades_snapshot_choice_id_and_rejects_unknown_id(self):
        precompute_card(self.chair, force=True)
        session = self.make_session()
        question = build_question(session, rng=random.Random(3))

        with self.assertRaisesMessage(ValueError, 'selected_choice_id'):
            grade_question(
                session=session,
                question_id=question.pk,
                selected_choice_id='not-in-snapshot',
            )
        graded = grade_question(
            session=session,
            question_id=question.pk,
            selected_choice_id=question.correct_choice_id,
            rng=random.Random(1),
        )
        self.assertTrue(graded.is_correct)
        self.assertEqual(graded.submitted_answer, '椅子')

    def test_learn_api_exposes_opaque_choices_and_ignores_frontend_text(self):
        precompute_card(self.chair, force=True)
        session = self.make_session()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        response = self.client.get(f'/api/learn-sessions/{session.pk}/question/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['hint_snapshot'], 'cái ghế')
        self.assertTrue(response.data['hint_available'])
        self.assertFalse(response.data['hint_required'])
        self.assertTrue(all('choice_id' in row for row in response.data['choices']))
        self.assertTrue(all('_candidate_id' not in row for row in response.data['choices']))
        stored = LearnQuestion.objects.get(pk=response.data['id'])
        answer = self.client.post(
            f'/api/learn-sessions/{session.pk}/answer/',
            {
                'question_id': stored.pk,
                'selected_choice_id': stored.correct_choice_id,
                'text': 'attacker-controlled-wrong-text',
            },
            format='json',
        )
        self.assertEqual(answer.status_code, 200)
        self.assertTrue(answer.data['is_correct'])
        self.assertEqual(answer.data['correct_choice_id'], stored.correct_choice_id)

    def test_pending_legacy_card_id_question_remains_gradeable(self):
        session = self.make_session()
        question = LearnQuestion.objects.create(
            session=session,
            card=self.chair,
            question_type=LearnQuestion.QuestionType.READING_TO_KANJI,
            direction=LearnSession.Direction.BACK_TO_FRONT,
            prompt_snapshot='いす',
            correct_answer_snapshot='椅子',
            choices=[
                {'card_id': self.chair.pk, 'text': '椅子'},
                {'card_id': self.school.pk, 'text': '学校'},
                {'card_id': self.study.pk, 'text': '勉強'},
                {'card_id': self.eat.pk, 'text': '食べる'},
            ],
        )

        resumed = build_question(session)
        self.assertEqual(resumed.pk, question.pk)
        public_choice_id = next(
            choice['choice_id']
            for choice in LearnQuestionSerializer(question).data['choices']
            if choice['text'] == '椅子'
        )
        graded = grade_question(
            session=session,
            question_id=question.pk,
            selected_choice_id=public_choice_id,
            rng=random.Random(1),
        )
        self.assertTrue(graded.is_correct)

    def test_reading_unique_excludes_homophones_when_other_choices_are_safe(self):
        card = Card.objects.create(
            deck=self.deck,
            front_content='吐く',
            front_reading='はく',
            back_content='Thở ra, nôn ra',
        )
        result = precompute_card(card, force=True)

        self.assertTrue(result.ready)
        self.assertEqual(result.ambiguity_mode, 'reading_unique')
        prepared = HiraganaKanjiDistractorSet.objects.get(card=card)
        candidates = set(
            prepared.candidates.filter(
                validation_status='accepted',
            ).values_list('display_text', flat=True)
        )
        self.assertEqual(candidates, {'泣く', '焼く', '解く'})
        self.assertTrue(candidates.isdisjoint({'掃く', '履く', '穿く'}))
        self.assertTrue(candidates.isdisjoint({'診る', '放る', '食べる'}))
        self.assertEqual(
            orthography_structure('吐く'),
            {
                'script_pattern': 'KH',
                'okurigana': 'く',
                'kanji_count': 1,
                'surface_length': 2,
            },
        )
        self.assertTrue(all(
            row.rank_features['same_okurigana']
            and row.rank_features['same_script_pattern']
            and row.rank_features['same_kanji_count']
            for row in prepared.candidates.filter(validation_status='accepted')
        ))
        question = build_question(self.make_session(card), rng=random.Random(4))
        self.assertEqual(question.hint_snapshot, 'Thở ra, nôn ra')
        self.assertTrue(question.hint_available)
        self.assertFalse(question.hint_required)

    def test_meaning_required_is_the_only_mode_that_allows_homophones(self):
        LexiconWrittenForm.objects.filter(
            written_form__in=['泣く', '焼く', '解く'],
        ).delete()
        clear_precompute_caches()
        self.addCleanup(clear_precompute_caches)
        card = Card.objects.create(
            deck=self.deck,
            front_content='吐く',
            front_reading='はく',
            back_content='Thở ra, nôn ra',
        )

        result = precompute_card(card, force=True)
        prepared = HiraganaKanjiDistractorSet.objects.get(card=card)

        self.assertTrue(result.ready)
        self.assertEqual(result.ambiguity_mode, 'meaning_required')
        self.assertEqual(
            set(prepared.candidates.filter(
                validation_status='accepted',
            ).values_list('display_text', flat=True)),
            {'掃く', '履く', '穿く'},
        )
        question = build_question(self.make_session(card), rng=random.Random(5))
        self.assertTrue(question.hint_required)
        self.assertTrue(question.hint_available)

    def test_alternative_orthography_of_same_lexeme_is_never_a_distractor(self):
        for index, (written, reading) in enumerate((
            ('重分', 'じゅぶん'),
            ('十文', 'じゅうもん'),
            ('充文', 'じゅうぶ'),
        )):
            self.make_lexicon_candidate(
                entry_id=920100 + index,
                written=written,
                reading=reading,
            )
        clear_precompute_caches()
        self.addCleanup(clear_precompute_caches)
        card = Card.objects.create(
            deck=self.deck,
            front_content='充分',
            front_reading='じゅうぶん',
            back_content='đủ',
        )
        result = precompute_card(card, force=True)
        prepared = HiraganaKanjiDistractorSet.objects.get(card=card)

        self.assertTrue(result.ready)
        self.assertEqual(
            {str(item) for item in prepared.accepted_orthographies},
            {'十分', '充分'},
        )
        self.assertFalse(
            prepared.candidates.filter(
                display_text='十分',
                validation_status='accepted',
            ).exists()
        )

    def test_missing_three_structure_matched_choices_without_hint_falls_back(self):
        LexiconWrittenForm.objects.filter(
            written_form__in=['泣く', '焼く', '解く'],
        ).delete()
        clear_precompute_caches()
        self.addCleanup(clear_precompute_caches)
        card = Card.objects.create(
            deck=self.deck,
            front_content='吐く',
            front_reading='はく',
            back_content='',
        )
        result = precompute_card(card, force=True)
        question = build_question(self.make_session(card), rng=random.Random(2))

        self.assertFalse(result.ready)
        self.assertEqual(result.error, 'insufficient_structural_pool')
        self.assertEqual(question.question_type, LearnQuestion.QuestionType.WRITTEN)
        self.assertEqual(question.ambiguity_mode, 'fallback_written_kanji')
        self.assertEqual(question.choices, [])

    def test_verified_stored_example_can_disambiguate_without_meaning(self):
        LexiconWrittenForm.objects.filter(
            written_form__in=['泣く', '焼く', '解く'],
        ).delete()
        clear_precompute_caches()
        self.addCleanup(clear_precompute_caches)
        card = Card.objects.create(
            deck=self.deck,
            front_content='吐く',
            front_reading='はく',
            back_content='',
            example_sentence='息を吐く。',
        )
        result = precompute_card(card, force=True)
        prepared = HiraganaKanjiDistractorSet.objects.get(card=card)

        self.assertTrue(result.ready)
        self.assertEqual(result.ambiguity_mode, 'meaning_required')
        self.assertEqual(prepared.context_snapshot, '息を（　）。')
        self.assertNotIn('吐く', prepared.context_snapshot)

    def test_usage_is_updated_and_selection_is_deterministic_with_fixed_seed(self):
        precompute_card(self.chair, force=True)
        session = self.make_session()
        before = sum(
            HiraganaKanjiDistractorCandidate.objects.filter(
                distractor_set__card=self.chair,
            ).values_list('usage_count', flat=True)
        )
        snapshot = get_prepared_choices(session, self.chair, rng=random.Random(11))
        after = sum(
            HiraganaKanjiDistractorCandidate.objects.filter(
                distractor_set__card=self.chair,
            ).values_list('usage_count', flat=True)
        )

        self.assertEqual(len(snapshot['choices']), 4)
        self.assertEqual(after - before, 3)

    def test_runtime_pool_read_has_a_bounded_query_count(self):
        precompute_card(self.chair, force=True)
        session = self.make_session()
        with CaptureQueriesContext(connection) as captured:
            snapshot = get_prepared_choices(
                session,
                self.chair,
                rng=random.Random(5),
            )
        self.assertEqual(len(snapshot['choices']), 4)
        self.assertLessEqual(len(captured), 6)

    def test_runtime_rejects_a_pool_row_whose_display_text_no_longer_matches_jmdict(self):
        precompute_card(self.chair, force=True)
        candidate = HiraganaKanjiDistractorCandidate.objects.filter(
            distractor_set__card=self.chair,
            validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
        ).first()
        candidate.display_text = '\u6905\u30ab'
        candidate.save(update_fields=['display_text'])

        self.assertIsNone(get_prepared_choices(self.make_session(), self.chair))

    def test_runtime_rejects_a_corrupt_candidate_that_points_to_the_target_lexeme(self):
        precompute_card(self.chair, force=True)
        prepared = HiraganaKanjiDistractorSet.objects.get(card=self.chair)
        candidate = prepared.candidates.filter(
            validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
        ).first()
        target_written = prepared.target_entry.written_forms.get(
            normalized_written_form=self.chair.front_content,
        )
        candidate.lexicon_written_form = target_written
        candidate.display_text = target_written.written_form
        candidate.normalized_text = target_written.normalized_written_form
        candidate.normalized_text_hash = normalized_written_hash(
            target_written.normalized_written_form,
        )
        candidate.save(update_fields=[
            'lexicon_written_form',
            'display_text',
            'normalized_text',
            'normalized_text_hash',
        ])

        self.assertIsNone(get_prepared_choices(self.make_session(), self.chair))

    def test_unverified_ai_proposal_is_not_imported_without_jmdict_evidence(self):
        accepted, reason = import_validated_candidate(
            self.chair,
            '偽字',
            source_type=HiraganaKanjiDistractorCandidate.SourceType.CODEX_BACKFILL,
        )

        self.assertFalse(accepted)
        self.assertEqual(reason, 'candidate_not_verified_or_safe')

    def test_candidate_validator_rejects_mixed_kanji_katakana_spelling(self):
        precompute_card(self.chair, force=True)
        target, error = resolve_target(self.chair)
        self.assertEqual(error, '')
        candidate = (
            HiraganaKanjiDistractorCandidate.objects.filter(
                distractor_set__card=self.chair,
                validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
            )
            .select_related('lexicon_written_form__entry')
            .prefetch_related('lexicon_written_form__entry__readings')
            .first()
            .lexicon_written_form
        )
        candidate.written_form = '\u6f22\u5b57\u30ab'
        candidate.normalized_written_form = '\u6f22\u5b57\u30ab'

        readings, reason = _validate_candidate(target, candidate, seen=set())

        self.assertIsNone(readings)
        self.assertEqual(reason, 'katakana_not_allowed')

    def test_candidate_validator_rejects_target_spelling_and_proper_names(self):
        target, error = resolve_target(self.chair)
        self.assertEqual(error, '')
        target_written = LexiconWrittenForm.objects.get(
            entry=target.entry,
            normalized_written_form=self.chair.front_content,
        )
        proper_name = LexiconWrittenForm.objects.get(
            entry__entry_id=3003,
        )

        readings, reason = _validate_candidate(target, target_written, seen=set())
        self.assertIsNone(readings)
        self.assertEqual(reason, 'unsafe_or_duplicate')
        readings, reason = _validate_candidate(target, proper_name, seen=set())
        self.assertIsNone(readings)
        self.assertEqual(reason, 'unsafe_or_duplicate')

    def test_every_precomputed_candidate_retains_active_jmdict_evidence(self):
        precompute_card(self.chair, force=True)
        rows = HiraganaKanjiDistractorCandidate.objects.filter(
            distractor_set__card=self.chair,
            validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
        ).select_related('lexicon_written_form__entry__snapshot')

        self.assertGreaterEqual(rows.count(), 3)
        self.assertTrue(all(
            row.lexicon_written_form_id
            and row.lexicon_written_form.entry.snapshot.is_active
            for row in rows
        ))

    def test_rerun_is_idempotent_and_dry_run_does_not_write(self):
        first = precompute_card(self.chair, force=True)
        count = HiraganaKanjiDistractorCandidate.objects.filter(
            distractor_set__card=self.chair,
        ).count()
        second = precompute_card(self.chair, force=True)
        self.assertEqual(first.candidate_count, second.candidate_count)
        self.assertEqual(
            HiraganaKanjiDistractorCandidate.objects.filter(
                distractor_set__card=self.chair,
            ).count(),
            count,
        )

        other = Card.objects.create(
            deck=self.deck,
            front_content='扱う',
            front_reading='あつかう',
            back_content='xử lý',
        )
        prepared_before = HiraganaKanjiDistractorSet.objects.get(card=other)
        candidate_count_before = prepared_before.candidates.count()
        result = precompute_card(other, force=True, dry_run=True)
        self.assertFalse(result.ready)
        self.assertEqual(result.error, 'insufficient_structural_pool')
        prepared_before.refresh_from_db()
        self.assertEqual(prepared_before.status, HiraganaKanjiDistractorSet.Status.PENDING)
        self.assertEqual(prepared_before.candidates.count(), candidate_count_before)

    def test_card_edit_marks_pool_stale_and_source_card_delete_is_safe(self):
        self.make_lexicon_candidate(
            entry_id=920200,
            written='位置',
            reading='いせ',
        )
        Card.objects.create(
            deck=self.deck,
            front_content='位置',
            front_reading='いせ',
            back_content='vị trí',
        )
        clear_precompute_caches()
        self.addCleanup(clear_precompute_caches)
        precompute_card(self.chair, force=True)
        source_candidate = HiraganaKanjiDistractorCandidate.objects.filter(
            distractor_set__card=self.chair,
            source_card__isnull=False,
        ).first()
        self.assertIsNotNone(source_candidate)
        source_card = source_candidate.source_card
        source_card.delete()
        source_candidate.refresh_from_db()
        self.assertIsNone(source_candidate.source_card_id)

        self.chair.front_reading = 'いすう'
        self.chair.save(update_fields=['front_reading'])
        prepared = HiraganaKanjiDistractorSet.objects.get(card=self.chair)
        self.assertEqual(prepared.status, HiraganaKanjiDistractorSet.Status.STALE)

    def test_management_command_dry_run_writes_no_pool(self):
        HiraganaKanjiDistractorSet.objects.all().delete()
        stdout = io.StringIO()
        call_command(
            'precompute_hiragana_kanji_distractors',
            card_id=self.chair.pk,
            dry_run=True,
            stdout=stdout,
        )
        report = json.loads(stdout.getvalue().splitlines()[-1])
        self.assertEqual(report['ai_provider_calls'], 0)
        self.assertEqual(report['runtime_network_calls'], 0)
        self.assertEqual(report['records_created'], 0)
        self.assertEqual(report['records_updated'], 0)
        self.assertEqual(report['records_staled'], 0)
        self.assertFalse(
            HiraganaKanjiDistractorSet.objects.filter(card=self.chair).exists()
        )

    def test_management_command_records_measured_remote_gate_checkpoints(self):
        stdout = io.StringIO()

        call_command(
            'precompute_hiragana_kanji_distractors',
            card_id=self.chair.pk,
            dry_run=True,
            batch_size=1,
            stdout=stdout,
        )

        payloads = [json.loads(line) for line in stdout.getvalue().splitlines()]
        checkpoints = [
            payload['remote_provider_gate']
            for payload in payloads
            if 'remote_provider_gate' in payload
        ]
        self.assertEqual(
            [checkpoint['checkpoint'] for checkpoint in checkpoints],
            ['before_batch', 'after_batch'],
        )
        self.assertEqual(
            [checkpoint['batch'] for checkpoint in checkpoints],
            [0, 1],
        )
        self.assertTrue(all(
            checkpoint['ai_provider_calls'] == 0
            for checkpoint in checkpoints
        ))
        self.assertTrue(all(
            checkpoint['runtime_network_calls'] == 0
            for checkpoint in checkpoints
        ))

        report = payloads[-1]
        self.assertEqual(report['ai_provider_calls'], 0)
        self.assertEqual(report['runtime_network_calls'], 0)

    def test_management_command_stops_plan_15d_on_runtime_network_attempt(self):
        real_precompute = precompute_card

        def leaking_precompute(*args, **kwargs):
            requests.get('https://remote-provider.invalid/v1/generate', timeout=1)
            return real_precompute(*args, **kwargs)

        stdout = io.StringIO()
        with (
            mock.patch('requests.sessions.Session.request') as underlying_network,
            mock.patch(
                'api.management.commands.precompute_hiragana_kanji_distractors.precompute_card',
                side_effect=leaking_precompute,
            ),
            self.assertRaisesMessage(CommandError, 'STOP PLAN 15D'),
        ):
            call_command(
                'precompute_hiragana_kanji_distractors',
                card_id=self.chair.pk,
                dry_run=True,
                stdout=stdout,
            )

        underlying_network.assert_not_called()
        checkpoints = [
            json.loads(line)['remote_provider_gate']
            for line in stdout.getvalue().splitlines()
            if 'remote_provider_gate' in line
        ]
        self.assertEqual(checkpoints[-1]['checkpoint'], 'violation')
        self.assertEqual(checkpoints[-1]['ai_provider_calls'], 0)
        self.assertEqual(checkpoints[-1]['runtime_network_calls'], 1)

    def test_management_command_stops_plan_15d_on_ai_provider_attempt(self):
        from api.services.test_mode import generate_provider_distractors

        provider = mock.Mock()
        real_precompute = precompute_card

        def leaking_precompute(*args, **kwargs):
            generate_provider_distractors(
                provider=provider,
                prompt='prompt',
                correct_answer='answer',
                language='Japanese',
                direction='front_to_back',
                difficulty='hard',
                count=1,
            )
            return real_precompute(*args, **kwargs)

        stdout = io.StringIO()
        with (
            mock.patch(
                'api.management.commands.precompute_hiragana_kanji_distractors.precompute_card',
                side_effect=leaking_precompute,
            ),
            self.assertRaisesMessage(CommandError, 'STOP PLAN 15D'),
        ):
            call_command(
                'precompute_hiragana_kanji_distractors',
                card_id=self.chair.pk,
                dry_run=True,
                stdout=stdout,
            )

        provider.generate_distractors.assert_not_called()
        checkpoints = [
            json.loads(line)['remote_provider_gate']
            for line in stdout.getvalue().splitlines()
            if 'remote_provider_gate' in line
        ]
        self.assertEqual(checkpoints[-1]['checkpoint'], 'violation')
        self.assertEqual(checkpoints[-1]['ai_provider_calls'], 1)
        self.assertEqual(checkpoints[-1]['runtime_network_calls'], 0)

    def test_management_command_rerun_is_idempotent_and_production_guarded(self):
        HiraganaKanjiDistractorSet.objects.all().delete()
        first_stdout = io.StringIO()
        call_command(
            'precompute_hiragana_kanji_distractors',
            card_id=self.chair.pk,
            force=True,
            stdout=first_stdout,
        )
        first_report = json.loads(first_stdout.getvalue().splitlines()[-1])
        self.assertGreaterEqual(first_report['records_created'], 4)
        self.assertEqual(first_report['records_staled'], 0)

        second_stdout = io.StringIO()
        call_command(
            'precompute_hiragana_kanji_distractors',
            card_id=self.chair.pk,
            force=True,
            stdout=second_stdout,
        )
        second_report = json.loads(second_stdout.getvalue().splitlines()[-1])
        self.assertEqual(second_report['records_created'], 0)
        self.assertGreaterEqual(second_report['records_updated'], 4)
        self.assertGreaterEqual(second_report['records_staled'], 3)

        skipped_stdout = io.StringIO()
        call_command(
            'precompute_hiragana_kanji_distractors',
            card_id=self.chair.pk,
            stdout=skipped_stdout,
        )
        skipped_report = json.loads(skipped_stdout.getvalue().splitlines()[-1])
        self.assertEqual(skipped_report['records_skipped'], 1)
        self.assertEqual(skipped_report['records_updated'], 0)
        self.assertEqual(
            HiraganaKanjiDistractorSet.objects.filter(card=self.chair).count(),
            1,
        )
        self.assertEqual(
            HiraganaKanjiDistractorCandidate.objects.filter(
                distractor_set__card=self.chair,
                validation_status='accepted',
            ).values('normalized_text_hash').distinct().count(),
            HiraganaKanjiDistractorCandidate.objects.filter(
                distractor_set__card=self.chair,
                validation_status='accepted',
            ).count(),
        )
        with override_settings(READING_DISTRACTOR_ENV='production'):
            with self.assertRaisesMessage(CommandError, 'production/remote'):
                call_command(
                    'precompute_hiragana_kanji_distractors',
                    card_id=self.chair.pk,
                    stdout=io.StringIO(),
                )

    def test_v5_ready_persistence_retains_source_dictionary_version(self):
        result = precompute_card(self.chair, force=True)
        prepared = HiraganaKanjiDistractorSet.objects.get(card=self.chair)

        self.assertTrue(result.ready)
        self.assertEqual(
            prepared.source_dictionary_version,
            active_jmdict_snapshot().source_version,
        )

    def test_v5_legitimate_fallback_retains_source_dictionary_version(self):
        with mock.patch(
            'api.services.hiragana_kanji_distractors._candidate_pool',
            return_value=([], {}),
        ):
            result = precompute_card(self.school, force=True)
        prepared = HiraganaKanjiDistractorSet.objects.get(card=self.school)

        self.assertFalse(result.ready)
        self.assertEqual(result.error, 'insufficient_structural_pool')
        self.assertEqual(
            prepared.source_dictionary_version,
            active_jmdict_snapshot().source_version,
        )

    def test_v5_unverified_target_shaped_like_card_1648_retains_provenance(self):
        card = Card.objects.create(
            deck=self.deck,
            front_content='上品な',
            front_reading='じょうひんな',
            back_content='thanh lịch',
        )

        result = precompute_card(card, force=True)
        prepared = HiraganaKanjiDistractorSet.objects.get(card=card)

        self.assertEqual(result.error, 'unverified_or_multiple_target_lexemes')
        self.assertEqual(
            prepared.source_dictionary_version,
            active_jmdict_snapshot().source_version,
        )

    def test_v5_unverified_target_shaped_like_card_1643_retains_provenance(self):
        card = Card.objects.create(
            deck=self.deck,
            front_content='邪魔な',
            front_reading='じゃまな',
            back_content='cản trở',
        )

        result = precompute_card(card, force=True)
        prepared = HiraganaKanjiDistractorSet.objects.get(card=card)

        self.assertEqual(result.error, 'unverified_or_multiple_target_lexemes')
        self.assertEqual(
            prepared.source_dictionary_version,
            active_jmdict_snapshot().source_version,
        )

    def test_v5_missing_provenance_is_not_current(self):
        precompute_card(self.chair, force=True)
        prepared = HiraganaKanjiDistractorSet.objects.get(card=self.chair)
        prepared.source_dictionary_version = ''
        prepared.save(update_fields=['source_dictionary_version'])

        self.assertIn(
            'version_mismatch',
            _reverse_violations(self.chair, prepared, active_jmdict_snapshot()),
        )
        regenerated = precompute_card(self.chair)
        prepared.refresh_from_db()
        self.assertEqual(regenerated.records_skipped, 0)
        self.assertEqual(
            prepared.source_dictionary_version,
            active_jmdict_snapshot().source_version,
        )

    def test_v5_runtime_rejects_empty_provenance(self):
        precompute_card(self.chair, force=True)
        prepared = HiraganaKanjiDistractorSet.objects.get(card=self.chair)
        prepared.source_dictionary_version = ''
        prepared.save(update_fields=['source_dictionary_version'])

        self.assertIsNone(get_prepared_choices(self.make_session(), self.chair))

    def test_v5_dry_run_and_persistence_use_identical_dictionary_provenance(self):
        card = Card.objects.create(
            deck=self.deck,
            front_content='上品な',
            front_reading='じょうひんな',
            back_content='thanh lịch',
        )
        snapshot = active_jmdict_snapshot()
        with mock.patch(
            'api.services.hiragana_kanji_distractors.active_jmdict_snapshot',
            return_value=snapshot,
        ) as active_snapshot:
            dry_run = precompute_card(card, force=True, dry_run=True)
            persisted = precompute_card(card, force=True)

        self.assertEqual(dry_run.error, persisted.error)
        self.assertEqual(active_snapshot.call_count, 2)
        self.assertEqual(
            HiraganaKanjiDistractorSet.objects.get(card=card).source_dictionary_version,
            snapshot.source_version,
        )

    def test_v5_repeated_generation_preserves_dictionary_provenance(self):
        card = Card.objects.create(
            deck=self.deck,
            front_content='邪魔な',
            front_reading='じゃまな',
            back_content='cản trở',
        )
        snapshot = active_jmdict_snapshot()

        first = precompute_card(card, force=True)
        first_source = HiraganaKanjiDistractorSet.objects.get(
            card=card,
        ).source_dictionary_version
        second = precompute_card(card, force=True)
        second_source = HiraganaKanjiDistractorSet.objects.get(
            card=card,
        ).source_dictionary_version

        self.assertEqual(first.error, second.error)
        self.assertEqual(first_source, snapshot.source_version)
        self.assertEqual(second_source, snapshot.source_version)

    def test_v5_dictionary_version_participates_in_currentness(self):
        precompute_card(self.chair, force=True)
        prepared = HiraganaKanjiDistractorSet.objects.get(card=self.chair)
        prepared.source_dictionary_version = 'JMdict-1900-01-01'
        prepared.save(update_fields=['source_dictionary_version'])

        self.assertIn(
            'version_mismatch',
            _reverse_violations(self.chair, prepared, active_jmdict_snapshot()),
        )
        self.assertIsNone(get_prepared_choices(self.make_session(), self.chair))

    def test_v5_provenance_persistence_does_not_change_ranking_or_choices(self):
        precompute_card(self.chair, force=True)
        prepared = HiraganaKanjiDistractorSet.objects.get(card=self.chair)
        before = list(
            prepared.candidates.filter(validation_status='accepted')
            .order_by('-rank_score', 'id')
            .values_list('lexicon_written_form__entry__entry_id', 'display_text', 'rank_score')
        )

        prepared.source_dictionary_version = active_jmdict_snapshot().source_version
        prepared.save(update_fields=['source_dictionary_version'])
        after = list(
            prepared.candidates.filter(validation_status='accepted')
            .order_by('-rank_score', 'id')
            .values_list('lexicon_written_form__entry__entry_id', 'display_text', 'rank_score')
        )

        self.assertEqual(after, before)

    def test_v6_provenance_persistence_does_not_mutate_k2h_v9(self):
        before = list(
            ReadingDistractorSet.objects.order_by('id').values_list(
                'id', 'validation_version', 'source_dictionary_version', 'status',
            )
        )

        precompute_card(self.chair, force=True)

        after = list(
            ReadingDistractorSet.objects.order_by('id').values_list(
                'id', 'validation_version', 'source_dictionary_version', 'status',
            )
        )
        self.assertEqual(READING_VALIDATION_VERSION, '8')
        self.assertEqual(after, before)

    def test_v5_provenance_paths_make_no_provider_or_network_calls(self):
        card = Card.objects.create(
            deck=self.deck,
            front_content='上品な',
            front_reading='じょうひんな',
            back_content='thanh lịch',
        )

        with RemoteProviderGate() as gate:
            result = precompute_card(card, force=True)

        self.assertEqual(result.error, 'unverified_or_multiple_target_lexemes')
        self.assertEqual(gate.ai_provider_calls, 0)
        self.assertEqual(gate.runtime_network_calls, 0)
