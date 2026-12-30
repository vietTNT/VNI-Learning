from collections import Counter
from unittest.mock import patch

from django.db import connection, transaction
from django.test import TestCase, override_settings

from api.ai.exceptions import AIProviderConnectionError
from api.models import (
    Card,
    Deck,
    DeckDistractorRebuildJob,
    DistractorGenerationJob,
    HiraganaKanjiDistractorCandidate,
    LexiconEntry,
    LexiconReading,
    LexiconSense,
    LexiconWrittenForm,
    User,
)
from api.services.distractor_generation import (
    enqueue_card_distractor_generation,
    process_next_deck_distractor_rebuild_job,
    process_next_distractor_generation_job,
)
from api.services.hiragana_kanji_distractors import (
    ALGORITHM_VERSION as H2K_DEFAULT_ALGORITHM_VERSION,
    IMPLEMENTED_RANKER_VERSION as H2K_RANKER_VERSION,
    IMPLEMENTED_VALIDATION_VERSION as H2K_VALIDATION_VERSION,
    VNEXT_ALGORITHM_VERSION as H2K_ALGORITHM_VERSION,
    _validate_candidate,
    expand_hiragana_kanji_candidates,
    precompute_card as precompute_h2k,
    resolve_target,
)
from api.services.learn import build_question, validate_final_question_choices
from api.services.lexicon import _cached_candidate_pool, mora_count
from api.services.reading_distractors import (
    READING_VALIDATION_VERSION as READING_DEFAULT_VERSION,
    READING_IMPLEMENTED_VERSION,
    get_prepared_reading_choices,
    precompute_card as precompute_k2h,
    resolve_card_reading_target,
)
from api.services.vnext_execution import (
    AIProviderBudget,
    CanaryExecutionContext,
    HIRAGANA_TO_KANJI,
    KANJI_TO_HIRAGANA,
)
from api.services.vnext_candidate_expansion import (
    AI_CANDIDATE_LAYER_VERSION,
    AI_CANDIDATES_PER_ATTEMPT,
    MAX_AI_ATTEMPTS_PER_CARD,
    expand_candidate_pool,
)
from api.services.vnext_simulation import simulate_h2k_vnext, simulate_k2h_vnext
from api.tests_reading_distractor_precompute import import_fixture


class StubProvider:
    provider_name = 'test-provider'

    def __init__(self, *batches, error=None):
        self.batches = list(batches)
        self.error = error
        self.calls = []

    def generate_distractors(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.batches.pop(0) if self.batches else []


def vnext_context(card_id, pipeline, *, budget=24):
    return CanaryExecutionContext.canary(
        run_id=f'PLAN16D-test-{card_id}-{pipeline}',
        allowed_targets={(card_id, pipeline)},
        version_overrides={
            KANJI_TO_HIRAGANA: READING_IMPLEMENTED_VERSION,
            HIRAGANA_TO_KANJI: H2K_ALGORITHM_VERSION,
        },
        ai_enabled=True,
        ai_budget=AIProviderBudget(max_calls=budget),
        provider_allowlist={'test-provider'},
        dry_run=True,
    )


@override_settings(DISTRACTOR_VNEXT_AI_ENABLED=True)
class VNextCandidateExpansionContractTests(TestCase):
    def test_versions_are_explicit_and_do_not_reuse_frozen_versions(self):
        self.assertEqual(READING_IMPLEMENTED_VERSION, '9')
        self.assertEqual(H2K_VALIDATION_VERSION, '6')
        self.assertEqual(H2K_ALGORITHM_VERSION, '6:6')
        self.assertEqual(AI_CANDIDATE_LAYER_VERSION, '1')

    def test_local_sufficient_pool_performs_zero_ai_calls(self):
        provider = StubProvider([{'text': 'unused'}])

        result = expand_candidate_pool(
            local_candidates=['a', 'b', 'c'],
            required_count=3,
            provider=provider,
            pipeline='kanji_to_hiragana',
            prompt='注ぐ',
            correct_answer='つぐ',
            blacklist={'つぐ', 'そそぐ'},
            validator=lambda text, _seen: (text, ''),
            normalize=str,
            card_id=1,
            execution_context=vnext_context(1, KANJI_TO_HIRAGANA),
        )

        self.assertEqual(result.accepted, ('a', 'b', 'c'))
        self.assertEqual(result.ai_attempt_count, 0)
        self.assertEqual(provider.calls, [])

    def test_ai_is_bounded_revalidated_and_receives_only_safe_context(self):
        provider = StubProvider(
            [{'text': 'bad'}, {'text': 'safe-1'}, {'text': 'safe-1'}],
            [{'text': 'safe-2'}],
        )

        def validator(text, _seen):
            return (None, 'quality_floor_failed') if text == 'bad' else (text, '')

        result = expand_candidate_pool(
            local_candidates=['local'],
            required_count=3,
            provider=provider,
            pipeline='hiragana_to_kanji',
            prompt='つぐ',
            correct_answer='注ぐ',
            blacklist={'注ぐ', '継ぐ'},
            validator=validator,
            normalize=str.casefold,
            card_id=1,
            execution_context=vnext_context(1, HIRAGANA_TO_KANJI),
        )

        self.assertEqual(result.accepted, ('local', 'safe-1', 'safe-2'))
        self.assertEqual(result.ai_attempt_count, 2)
        self.assertLessEqual(result.ai_attempt_count, MAX_AI_ATTEMPTS_PER_CARD)
        self.assertEqual(result.rejection_reasons['quality_floor_failed'], 1)
        self.assertEqual(result.rejection_reasons['duplicate_ai_candidate'], 1)
        self.assertTrue(all(call['count'] == AI_CANDIDATES_PER_ATTEMPT for call in provider.calls))
        prompt = provider.calls[0]['prompt']
        self.assertIn('注ぐ', prompt)
        self.assertIn('継ぐ', prompt)
        self.assertNotIn('email', prompt.casefold())
        self.assertNotIn('token', prompt.casefold())

    def test_correct_alternate_existing_and_malformed_candidates_fail_closed(self):
        provider = StubProvider([
            {'text': 'つぐ'},
            {'text': 'そそぐ'},
            {'text': 'existing'},
            {'text': ''},
            {'wrong': 'shape'},
            'not-an-object',
            {'text': 'safe'},
        ])

        def validator(text, _seen):
            if text == 'existing':
                return None, 'duplicate_existing_system_word'
            return text, ''

        result = expand_candidate_pool(
            local_candidates=[],
            required_count=3,
            provider=provider,
            pipeline='kanji_to_hiragana',
            prompt='注ぐ',
            correct_answer='つぐ',
            blacklist={'つぐ', 'そそぐ'},
            validator=validator,
            normalize=str,
            card_id=1,
            execution_context=vnext_context(1, KANJI_TO_HIRAGANA),
        )

        self.assertEqual(result.accepted, ('safe',))
        self.assertEqual(result.rejection_reasons['correct_target_collision'], 1)
        self.assertEqual(result.rejection_reasons['alternate_valid_answer'], 1)
        self.assertEqual(result.rejection_reasons['duplicate_existing_system_word'], 1)
        self.assertEqual(result.rejection_reasons['malformed_ai_candidate'], 3)

    def test_malformed_payload_provider_failure_and_gemini_provider_fail_closed(self):
        for provider, expected in (
            (StubProvider({'not': 'a-list'}), 'malformed_ai_response'),
            (StubProvider(error=AIProviderConnectionError('offline')), 'provider_failure'),
        ):
            with self.subTest(expected=expected):
                result = expand_candidate_pool(
                    local_candidates=[],
                    required_count=3,
                    provider=provider,
                    pipeline='kanji_to_hiragana',
                    prompt='注ぐ',
                    correct_answer='つぐ',
                    blacklist={'つぐ', 'そそぐ'},
                    validator=lambda text, _seen: (text, ''),
                    normalize=str,
                    card_id=1,
                    execution_context=vnext_context(1, KANJI_TO_HIRAGANA),
                )
                self.assertEqual(result.accepted, ())
                self.assertGreater(result.rejection_reasons[expected], 0)

        unavailable = expand_candidate_pool(
            local_candidates=[], required_count=3, provider=None,
            pipeline='kanji_to_hiragana', prompt='注ぐ', correct_answer='つぐ',
            blacklist={'つぐ', 'そそぐ'}, validator=lambda text, _seen: (text, ''),
            normalize=str, card_id=1,
            execution_context=vnext_context(1, KANJI_TO_HIRAGANA),
        )
        self.assertEqual(unavailable.rejection_reasons['provider_failure'], 1)

        gemini = StubProvider([{'text': 'unsafe'}])
        gemini.provider_name = 'Gemini'
        result = expand_candidate_pool(
            local_candidates=[], required_count=3, provider=gemini,
            pipeline='kanji_to_hiragana', prompt='注ぐ', correct_answer='つぐ',
            blacklist={'つぐ', 'そそぐ'}, validator=lambda text, _seen: (text, ''),
            normalize=str, card_id=1,
            execution_context=vnext_context(1, KANJI_TO_HIRAGANA),
        )
        self.assertEqual(result.accepted, ())
        self.assertEqual(result.rejection_reasons['gemini_forbidden'], 1)
        self.assertEqual(gemini.calls, [])


@override_settings(DISTRACTOR_VNEXT_AI_ENABLED=True)
class K2HCardAuthoritativeVNextTests(TestCase):
    def setUp(self):
        self.snapshot = import_fixture()
        self.user = User.objects.create_user(username='vnext-k2h')
        self.deck = Deck.objects.create(
            user=self.user, title='VNext', front_lang='Japanese',
            back_lang='Vietnamese', level='n2',
        )
        self.tsugu = Card.objects.create(
            deck=self.deck, front_content='注ぐ', front_reading='つぐ', back_content='rót vào cốc',
        )
        self.sosogu = Card.objects.create(
            deck=self.deck, front_content='注ぐ', front_reading='そそぐ', back_content='dồn vào',
        )
        self._add_reading_candidates((
            'ぬぐ', 'すぐ', 'ふぐ', 'こぐ', 'ぞそぐ', 'そぞぐ', 'ぞぞぐ',
        ))

    def _add_reading_candidates(self, readings):
        for offset, reading in enumerate(readings, start=1):
            entry = LexiconEntry.objects.create(
                snapshot=self.snapshot, entry_id=910000 + offset,
                part_of_speech=['v5g'], priority_score=1,
            )
            LexiconWrittenForm.objects.create(
                entry=entry, written_form=f'候補語{offset}',
                normalized_written_form=f'候補語{offset}',
            )
            LexiconReading.objects.create(
                entry=entry, reading=reading, normalized_reading=reading,
                mora_count=mora_count(reading), is_hiragana=True,
                is_eligible_distractor=True, priority_score=1,
            )
            LexiconSense.objects.create(entry=entry, sense_index=0, glosses=['candidate'])
        _cached_candidate_pool.cache_clear()

    def _assert_card_authoritative_pool(self, card, forbidden):
        context = vnext_context(card.pk, KANJI_TO_HIRAGANA)
        resolution = resolve_card_reading_target(
            card,
            validation_version=READING_IMPLEMENTED_VERSION,
        )
        self.assertEqual(resolution.error, '')
        self.assertEqual(set(resolution.valid_readings), {'つぐ', 'そそぐ'})
        result = precompute_k2h(
            card,
            force=True,
            validation_version=READING_IMPLEMENTED_VERSION,
            execution_context=context,
        )
        self.assertTrue(result.ready, result.error)
        distractors = {
            row['text'] for row in get_prepared_reading_choices(
                card,
                increment_usage=False,
                validation_version=READING_IMPLEMENTED_VERSION,
            )
        }
        self.assertNotIn(forbidden, distractors)
        choices = [
            {'card_id': card.pk, 'text': card.front_reading},
            *[
                {'card_id': row['card_id'], 'text': row['text']}
                for row in get_prepared_reading_choices(
                    card,
                    increment_usage=False,
                    validation_version=READING_IMPLEMENTED_VERSION,
                )
            ],
        ]
        self.assertTrue(validate_final_question_choices(
            'reading_multiple_choice', card=card,
            correct_answer=card.front_reading, choices=choices,
            valid_target_readings=resolution.valid_readings,
        ))
        self.assertEqual(
            {choice['text'] for choice in choices} & set(resolution.valid_readings),
            {card.front_reading},
        )

    def test_both_tsugu_cards_are_independent_and_alternates_are_blacklisted(self):
        self._assert_card_authoritative_pool(self.tsugu, 'そそぐ')
        self._assert_card_authoritative_pool(self.sosogu, 'つぐ')

    def test_external_reading_not_in_deck_is_never_promoted_to_correct(self):
        self.sosogu.delete()
        resolution = resolve_card_reading_target(
            self.tsugu,
            validation_version=READING_IMPLEMENTED_VERSION,
        )

        self.assertEqual(resolution.card_correct_reading, 'つぐ')
        self.assertIn('そそぐ', resolution.valid_readings)
        self._assert_card_authoritative_pool(self.tsugu, 'そそぐ')

    def test_multi_reading_shortage_uses_hiragana_typing_not_safe_written(self):
        with (
            patch('api.services.reading_distractors.ranked_distractor_candidates', return_value=[]),
            patch('api.services.reading_distractors.find_verified_shape_reading_candidates', return_value=[]),
            patch('api.services.reading_distractors.find_same_deck_reading_candidates', return_value=[]),
            patch('api.services.reading_distractors._safe_rule_based_reading_specs', return_value=[]),
        ):
            result = precompute_k2h(
                self.tsugu,
                force=True,
                allow_ai=False,
                validation_version=READING_IMPLEMENTED_VERSION,
                execution_context=vnext_context(
                    self.tsugu.pk,
                    KANJI_TO_HIRAGANA,
                ),
            )

        self.assertFalse(result.ready)
        self.assertEqual(result.error, 'insufficient_verified_distractors')
        session = self._session(self.tsugu)
        context = vnext_context(self.tsugu.pk, KANJI_TO_HIRAGANA)
        with (
            patch('api.services.learn._reading_choice_distractors', return_value=[]),
            patch(
                'api.services.vnext_execution.configured_routing_context',
                return_value=context,
            ),
        ):
            question = build_question(session)
        self.assertEqual(question.question_type, 'reading')
        self.assertEqual(question.correct_answer_snapshot, 'つぐ')

    def test_v9_replaces_a_pending_v8_safe_written_fallback(self):
        context = vnext_context(self.tsugu.pk, KANJI_TO_HIRAGANA)
        result = precompute_k2h(
            self.tsugu,
            force=True,
            validation_version=READING_IMPLEMENTED_VERSION,
            execution_context=context,
        )
        self.assertTrue(result.ready, result.error)
        session = self._session(self.tsugu)
        from api.models import LearnQuestion
        stale = LearnQuestion.objects.create(
            session=session,
            card=self.tsugu,
            question_type=LearnQuestion.QuestionType.WRITTEN,
            direction='front_to_back',
            prompt_snapshot=self.tsugu.front_content,
            correct_answer_snapshot=self.tsugu.back_content,
            ambiguity_mode='fallback_written_reading',
        )

        with patch(
            'api.services.vnext_execution.configured_routing_context',
            return_value=context,
        ):
            question = build_question(session)

        self.assertFalse(LearnQuestion.objects.filter(pk=stale.pk).exists())
        self.assertEqual(
            question.question_type,
            LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
        )
        self.assertEqual(question.correct_answer_snapshot, 'つぐ')

    def test_local_shortage_can_be_rescued_only_by_locally_validated_ai_candidates(self):
        provider = StubProvider([
            {'text': 'ぬぐ'}, {'text': 'すぐ'}, {'text': 'ふぐ'},
        ])
        with (
            patch('api.services.reading_distractors.ranked_distractor_candidates', return_value=[]),
            patch('api.services.reading_distractors.find_verified_shape_reading_candidates', return_value=[]),
            patch('api.services.reading_distractors.find_same_deck_reading_candidates', return_value=[]),
            patch('api.services.reading_distractors._safe_rule_based_reading_specs', return_value=[]),
        ):
            result = precompute_k2h(
                self.tsugu, force=True, allow_ai=True, provider=provider,
                validation_version=READING_IMPLEMENTED_VERSION,
                execution_context=vnext_context(
                    self.tsugu.pk,
                    KANJI_TO_HIRAGANA,
                ),
            )

        self.assertTrue(result.ready, result.error)
        self.assertEqual(result.ai_attempt_count, 1)
        self.assertEqual(len(get_prepared_reading_choices(
            self.tsugu,
            increment_usage=False,
            validation_version=READING_IMPLEMENTED_VERSION,
        )), 3)

    def test_ai_correct_alternate_and_existing_system_reading_are_rejected_then_type(self):
        Card.objects.create(
            deck=self.deck, front_content='既存', front_reading='ぬぐ', back_content='existing',
        )
        provider = StubProvider(
            [{'text': 'つぐ'}, {'text': 'そそぐ'}, {'text': 'ぬぐ'}],
            [{'text': 'つぐ'}],
        )
        with (
            patch('api.services.reading_distractors.ranked_distractor_candidates', return_value=[]),
            patch('api.services.reading_distractors.find_verified_shape_reading_candidates', return_value=[]),
            patch('api.services.reading_distractors.find_same_deck_reading_candidates', return_value=[]),
            patch('api.services.reading_distractors._safe_rule_based_reading_specs', return_value=[]),
        ):
            result = precompute_k2h(
                self.tsugu, force=True, allow_ai=True, provider=provider,
                validation_version=READING_IMPLEMENTED_VERSION,
                execution_context=vnext_context(
                    self.tsugu.pk,
                    KANJI_TO_HIRAGANA,
                ),
            )

        self.assertFalse(result.ready)
        self.assertEqual(result.ai_attempt_count, MAX_AI_ATTEMPTS_PER_CARD)
        self.assertEqual(result.rejected_reasons['correct_target_collision'], 2)
        self.assertEqual(result.rejected_reasons['alternate_valid_answer'], 1)
        self.assertEqual(result.rejected_reasons['duplicate_existing_system_word'], 1)

    def test_source_invalid_pair_still_uses_safe_written(self):
        invalid = Card.objects.create(
            deck=self.deck, front_content='未知語', front_reading='みちご', back_content='unknown',
        )
        result = precompute_k2h(
            invalid,
            force=True,
            allow_ai=True,
            provider=StubProvider(),
            validation_version=READING_IMPLEMENTED_VERSION,
            execution_context=vnext_context(
                invalid.pk,
                KANJI_TO_HIRAGANA,
            ),
        )
        self.assertFalse(result.ready)
        self.assertEqual(result.error, 'source_reading_not_in_jmdict')
        session = self._session(invalid)
        question = build_question(session)
        self.assertEqual(question.question_type, 'written')
        self.assertEqual(question.ambiguity_mode, 'fallback_written_reading')

    def _session(self, card):
        from api.models import LearnQuestion, LearnSession, LearnSessionCard
        session = LearnSession.objects.create(
            user=self.user, deck=self.deck, scope='all', direction='front_to_back',
            enabled_question_types=[LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE],
            total_cards=1,
        )
        LearnSessionCard.objects.create(session=session, card=card, queue_position=0)
        return session


@override_settings(DISTRACTOR_VNEXT_AI_ENABLED=True)
class H2KCardAuthoritativeVNextTests(TestCase):
    def setUp(self):
        self.snapshot = import_fixture()
        self.user = User.objects.create_user(username='vnext-h2k')
        self.deck = Deck.objects.create(
            user=self.user, title='Reverse', front_lang='Japanese',
            back_lang='Vietnamese', level='n2',
        )
        self.card = Card.objects.create(
            deck=self.deck, front_content='椅子', front_reading='いす', back_content='ghế',
        )

    def _written(self, entry_id, written, reading, *, labels=(), pos=('n',)):
        entry = LexiconEntry.objects.create(
            snapshot=self.snapshot, entry_id=entry_id,
            part_of_speech=list(pos), priority_score=1,
        )
        LexiconReading.objects.create(
            entry=entry, reading=reading, normalized_reading=reading,
            mora_count=mora_count(reading), is_hiragana=True,
            is_eligible_distractor=True, priority_score=1,
        )
        LexiconSense.objects.create(entry=entry, sense_index=0, glosses=['candidate'])
        return LexiconWrittenForm.objects.create(
            entry=entry, written_form=written, normalized_written_form=written,
            usage_labels=list(labels),
        )

    def test_current_card_written_form_is_the_only_target_authority(self):
        target, error = resolve_target(self.card)
        self.assertEqual(error, '')
        self.assertEqual(target.target_orthography, '椅子')

        external = self._written(920001, '倚子', 'いす')
        readings, reason = _validate_candidate(target, external, seen=set())
        self.assertIsNone(readings)
        self.assertEqual(reason, 'homophone_excluded_from_reading_unique')
        target_again, _ = resolve_target(self.card)
        self.assertEqual(target_again.target_orthography, '椅子')

    def test_ai_candidates_must_pass_orthography_quality_and_canonical_dedupe(self):
        target, _ = resolve_target(self.card)
        safe = self._written(920010, '意思', 'いし')
        blocked = self._written(920011, '古椅', 'いし', labels=('rK',))
        far = self._written(920012, '超長候補語', 'ちょうちょうこうほご')
        alternate_same_entry = LexiconWrittenForm.objects.create(
            entry=safe.entry, written_form='意志', normalized_written_form='意志',
        )
        provider = StubProvider([{'text': blocked.written_form}, {'text': far.written_form}, {'text': alternate_same_entry.written_form}])

        result = expand_hiragana_kanji_candidates(
            self.card, target, self.snapshot,
            local_candidates=[self._candidate_evidence(target, safe)],
            provider=provider,
            required_count=3,
            execution_context=vnext_context(
                self.card.pk,
                HIRAGANA_TO_KANJI,
            ),
            ranker_version=H2K_RANKER_VERSION,
        )

        self.assertEqual(len(result.accepted), 1)
        self.assertEqual(result.rejection_reasons['blocked_orthography_usage_label'], 1)
        self.assertEqual(result.rejection_reasons['target_relative_quality_too_low'], 1)
        self.assertEqual(result.rejection_reasons['duplicate_canonical_lexeme'], 1)

    def test_safe_ai_candidate_can_be_accepted_but_shortage_still_types(self):
        safe_rows = [
            self._written(920020 + index, written, reading)
            for index, (written, reading) in enumerate((('意思', 'いし'), ('医師', 'いし'), ('椅し', 'いし')))
        ]
        provider = StubProvider([{'text': row.written_form} for row in safe_rows])
        target, _ = resolve_target(self.card)
        result = expand_hiragana_kanji_candidates(
            self.card, target, self.snapshot, local_candidates=[],
            provider=provider, required_count=3,
            execution_context=vnext_context(
                self.card.pk,
                HIRAGANA_TO_KANJI,
            ),
            ranker_version=H2K_RANKER_VERSION,
        )
        self.assertEqual(len(result.accepted), 3)
        self.assertEqual(len({row.written_form.entry_id for row in result.accepted}), 3)

        with patch('api.services.hiragana_kanji_distractors._candidate_pool', return_value=([], {})):
            fallback = precompute_h2k(
                self.card, force=True, allow_ai=True, provider=StubProvider([], []),
                validation_version=H2K_VALIDATION_VERSION,
                ranker_version=H2K_RANKER_VERSION,
                execution_context=vnext_context(
                    self.card.pk,
                    HIRAGANA_TO_KANJI,
                ),
            )
        self.assertFalse(fallback.ready)
        self.assertEqual(fallback.ai_attempt_count, MAX_AI_ATTEMPTS_PER_CARD)

    def _candidate_evidence(self, target, written):
        from api.services.hiragana_kanji_distractors import CandidateEvidence, _rank_candidate
        readings = list(written.entry.readings.all())
        score, group, features = _rank_candidate(
            target, written, readings, same_deck=False, deck_level=self.deck.level,
        )
        features['quality_floor_pass'] = True
        return CandidateEvidence(
            written_form=written,
            source_type=HiraganaKanjiDistractorCandidate.SourceType.JMDICT,
            source_card_id=None,
            candidate_group=group,
            score=score,
            features=features,
        )


@override_settings(
    DISTRACTOR_PRECOMPUTE_ENABLED=False,
    DISTRACTOR_LEXICON_PRECOMPUTE_ENABLED=True,
    DISTRACTOR_VNEXT_AI_ENABLED=True,
)
class VNextNewCardSchedulingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='vnext-jobs')
        self.deck = Deck.objects.create(
            user=self.user, title='Jobs', front_lang='Japanese', back_lang='Vietnamese',
        )
        DeckDistractorRebuildJob.objects.all().delete()
        DistractorGenerationJob.objects.all().delete()

    def test_single_card_and_bulk_import_schedule_versioned_jobs_idempotently(self):
        with self.captureOnCommitCallbacks(execute=True):
            card = Card.objects.create(
                deck=self.deck, front_content='猫', front_reading='ねこ', back_content='cat',
            )
        self.assertEqual(DeckDistractorRebuildJob.objects.filter(deck=self.deck).count(), 1)
        self.assertTrue(process_next_deck_distractor_rebuild_job())
        self.assertEqual(DistractorGenerationJob.objects.filter(card=card).count(), 2)
        self.assertEqual(
            set(DistractorGenerationJob.objects.filter(card=card).values_list('algorithm_version', flat=True)),
            {READING_DEFAULT_VERSION, H2K_DEFAULT_ALGORITHM_VERSION},
        )
        enqueue_card_distractor_generation(card)
        enqueue_card_distractor_generation(card)
        self.assertEqual(DistractorGenerationJob.objects.filter(card=card).count(), 2)

        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                cards = Card.objects.bulk_create([
                    Card(deck=self.deck, front_content='犬', front_reading='いぬ', back_content='dog'),
                    Card(deck=self.deck, front_content='鳥', front_reading='とり', back_content='bird'),
                ])
                from api.services.reading_distractors import request_deck_rebuild
                request_deck_rebuild(self.deck.pk)
        process_next_deck_distractor_rebuild_job()
        for imported in cards:
            self.assertEqual(DistractorGenerationJob.objects.filter(card=imported).count(), 2)

    def test_default_worker_keeps_ai_off_after_transaction_commit(self):
        card = Card.objects.create(
            deck=self.deck, front_content='猫', front_reading='ねこ', back_content='cat',
        )
        DistractorGenerationJob.objects.all().delete()
        enqueue_card_distractor_generation(card)
        job = DistractorGenerationJob.objects.filter(
            card=card, pipeline='kanji_to_hiragana',
        ).first()
        DistractorGenerationJob.objects.exclude(pk=job.pk).delete()

        from api.services.reading_distractors import PrecomputeResult
        with patch('api.services.distractor_generation.precompute_reading_distractors') as precompute:
            precompute.side_effect = lambda *args, **kwargs: (
                self.assertFalse(connection.in_atomic_block)
                or PrecomputeResult(card_id=card.pk, ready=False, status='queued', error='insufficient_verified_distractors')
            )
            self.assertTrue(process_next_distractor_generation_job())
        precompute.assert_called_once_with(card, force=True, allow_ai=False)

    def test_provider_failure_does_not_roll_back_card_persistence(self):
        with self.captureOnCommitCallbacks(execute=True):
            card = Card.objects.create(
                deck=self.deck, front_content='猫', front_reading='ねこ', back_content='cat',
            )
        provider = StubProvider(error=AIProviderConnectionError('offline'))
        result = expand_candidate_pool(
            local_candidates=[], required_count=3, provider=provider,
            pipeline='kanji_to_hiragana', prompt='猫', correct_answer='ねこ',
            blacklist={'ねこ'}, validator=lambda text, _seen: (text, ''), normalize=str,
            card_id=card.pk,
            execution_context=vnext_context(card.pk, KANJI_TO_HIRAGANA),
        )
        self.assertTrue(Card.objects.filter(pk=card.pk).exists())
        self.assertEqual(result.accepted, ())
        self.assertGreater(result.rejection_reasons['provider_failure'], 0)


class VNextSimulationTests(TestCase):
    def setUp(self):
        import_fixture()
        self.user = User.objects.create_user(username='vnext-simulation')
        self.deck = Deck.objects.create(
            user=self.user, title='Simulation', front_lang='Japanese', back_lang='Vietnamese',
        )
        self.card = Card.objects.create(
            deck=self.deck, front_content='椅子', front_reading='いす', back_content='chair',
        )

    def test_read_only_simulation_never_persists_vnext_pools_or_calls_ai(self):
        before_k2h = list(
            self.card.reading_distractor_set.assignments.values_list('id', flat=True)
        ) if hasattr(self.card, 'reading_distractor_set') else []
        before_h2k = list(
            self.card.hiragana_kanji_distractor_set.candidates.values_list('id', flat=True)
        ) if hasattr(self.card, 'hiragana_kanji_distractor_set') else []

        k2h = simulate_k2h_vnext(card_ids=[self.card.pk])
        h2k = simulate_h2k_vnext(card_ids=[self.card.pk])

        self.assertEqual(k2h['report']['eligible'], 1)
        self.assertEqual(h2k['report']['eligible'], 1)
        self.assertEqual(k2h['ai_simulation'], 'disabled_replay_none')
        self.assertEqual(h2k['ai_simulation'], 'disabled_replay_none')
        after_k2h = list(
            self.card.reading_distractor_set.assignments.values_list('id', flat=True)
        ) if hasattr(self.card, 'reading_distractor_set') else []
        after_h2k = list(
            self.card.hiragana_kanji_distractor_set.candidates.values_list('id', flat=True)
        ) if hasattr(self.card, 'hiragana_kanji_distractor_set') else []
        self.assertEqual(after_k2h, before_k2h)
        self.assertEqual(after_h2k, before_h2k)
