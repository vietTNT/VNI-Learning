import io
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from api.models import (Card, Deck, User, LexiconEntry, LexiconReading, LexiconWrittenForm,
                        KanjiDistractorReview, ReadingDistractorSet, LearnSession,
                        LearnSessionCard, LearnQuestion)
from api.services.kanji_review import PIPELINES, content_version, validate_candidates
from api.services.lexicon import active_jmdict_snapshot
from api.services import reading_distractors as kh, hiragana_kanji_distractors as hk
from api.services.vnext_execution import resolve_required_version


class AdminKanjiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('import_jmdict', str(Path(__file__).parent / 'testdata/jmdict_tiny.xml'), stdout=io.StringIO())
        snapshot = active_jmdict_snapshot()
        for index, (written, reading) in enumerate([('引く', 'ひく'), ('敷く', 'しく'), ('聞く', 'きく'), ('行く', 'いく')]):
            entry = LexiconEntry.objects.create(snapshot=snapshot, entry_id=6000 + index, part_of_speech=['v5k'], priority_score=1)
            LexiconWrittenForm.objects.create(entry=entry, written_form=written, normalized_written_form=written)
            LexiconReading.objects.create(entry=entry, reading=reading, normalized_reading=reading, mora_count=2,
                                          is_hiragana=True, is_eligible_distractor=True, priority_score=1)
        cls.staff = User.objects.create_user(username='editor', is_staff=True)
        cls.user = User.objects.create_user(username='learner')
        cls.deck = Deck.objects.create(user=cls.user, title='Kanji', front_lang='Japanese')
        cls.card = Card.objects.create(deck=cls.deck, front_content='引く', front_reading='ひく', back_content='kéo')

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client = APIClient()
        self.client.force_authenticate(self.staff)

    def url(self, pipeline=PIPELINES[0]):
        return f'/api/admin-console/kanji-distractors/{self.card.pk}/{pipeline}/'

    def post(self, action, pipeline=PIPELINES[0], **kwargs):
        review = KanjiDistractorReview.objects.filter(card=self.card, pipeline=pipeline).first()
        return self.client.post(self.url(pipeline), dict(action=action, revision=review.revision if review else 0,
                                                        content_version=content_version(self.card, pipeline), **kwargs), format='json')

    def test_permissions(self):
        for user in (None, self.user):
            self.client.force_authenticate(user)
            for method, url in [('get', '/api/admin-console/kanji-distractors/'),
                                ('get', '/api/admin-console/kanji-distractors/?decks_only=1'),
                                ('get', self.url()), ('post', self.url())]:
                self.assertIn(getattr(self.client, method)(url).status_code, (401, 403))

    def test_deck_options_load_without_auditing_cards(self):
        other = Deck.objects.create(user=self.user, title='English', front_lang='English')
        Card.objects.create(deck=other, front_content='hello')
        with patch('api.admin_kanji.issue') as check, patch('api.admin_kanji.reuse_saved_pool') as reuse:
            response = self.client.get('/api/admin-console/kanji-distractors/', {'decks_only': 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['decks'], [{'id': self.deck.pk, 'title': self.deck.title}])
        check.assert_not_called()
        reuse.assert_not_called()

    def test_unknown_selected_deck_returns_not_found(self):
        response = self.client.get('/api/admin-console/kanji-distractors/', {'deck': 999999, 'assess_database': 1})
        self.assertEqual(response.status_code, 404)

    def test_expensive_checks_require_a_selected_deck(self):
        endpoint = '/api/admin-console/kanji-distractors/'
        with patch('api.admin_kanji.issue') as check, patch('api.admin_kanji.reuse_saved_pool') as reuse:
            for method, url in [('get', endpoint + '?assess_database=1'), ('post', endpoint)]:
                response = getattr(self.client, method)(url)
                self.assertEqual(response.status_code, 400)
                self.assertIn('bộ thẻ', response.data['detail'])
        check.assert_not_called()
        reuse.assert_not_called()

    def test_selected_deck_scan_never_checks_other_decks(self):
        from api.admin_kanji import issue
        other = Deck.objects.create(user=self.user, title='Other', front_lang='Japanese')
        Card.objects.create(deck=other, front_content='聞く', front_reading='きく')
        with patch('api.admin_kanji.issue', wraps=issue) as check:
            response = self.client.post('/api/admin-console/kanji-distractors/' +
                                        f'?deck={self.deck.pk}&pipeline={PIPELINES[0]}&assess_database=1')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(check.call_count, 1)
        self.assertEqual(check.call_args.args[0].deck_id, self.deck.pk)

    def test_pagination_reuses_audit_but_explicit_recheck_and_edits_refresh_it(self):
        from api.admin_kanji import issue
        endpoint = '/api/admin-console/kanji-distractors/'
        with patch('api.admin_kanji.issue', wraps=issue) as check:
            first = self.client.get(endpoint, {'page_size': 1})
            self.assertEqual(first.status_code, 200)
            calls = check.call_count
            self.assertGreater(calls, 0)
            second = self.client.get(endpoint, {'page_size': 1, 'page': 2})
            self.assertEqual(second.status_code, 200)
            self.assertEqual(check.call_count, calls)
            self.client.get(endpoint, {'recheck': 1})
            self.assertGreater(check.call_count, calls)
            calls = check.call_count
            with self.captureOnCommitCallbacks(execute=True):
                self.post('save', candidates=['しく'])
            updated = self.client.get(endpoint)
            self.assertGreater(check.call_count, calls)
            self.assertIn('pending_review', [row['state'] for row in updated.data['results']])

    def test_completed_underfilled_pool_is_listed(self):
        ReadingDistractorSet.objects.create(card=self.card, status='completed')
        response = self.client.get('/api/admin-console/kanji-distractors/')
        self.assertEqual(response.status_code, 200)
        row = next(x for x in response.data['results'] if x['pipeline'] == PIPELINES[0])
        self.assertEqual(row['valid_count'], 0)
        self.assertIn('insufficient_candidates', row['reasons'])

    def test_database_candidates_are_available_without_persisted_pool_or_ai(self):
        endpoint = '/api/admin-console/kanji-distractors/'
        params = {'deck': self.deck.pk, 'pipeline': PIPELINES[0], 'assess_database': 1, 'all': 1}
        with patch('api.services.reading_distractors._expand_with_ai_candidates') as ai:
            response = self.client.get(endpoint, params)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['results'], [])
        self.assertEqual(response.data['statistics']['database_ready'], 1)
        self.assertFalse(ReadingDistractorSet.objects.filter(card=self.card).exists())
        ai.assert_not_called()
        response = self.client.get(endpoint, {**params, 'state': 'database_ready'})
        row = response.data['results'][0]
        self.assertEqual(row['valid_count'], 3)
        self.assertEqual(row['availability'], 'database')
        self.assertEqual(len(row['current']), 3)

    def test_database_readiness_keeps_manual_draft_visible(self):
        self.post('save', candidates=['しく'])
        response = self.client.get('/api/admin-console/kanji-distractors/', {
            'deck': self.deck.pk, 'pipeline': PIPELINES[0], 'assess_database': 1,
        })
        row = response.data['results'][0]
        self.assertEqual(row['state'], 'pending_review')
        self.assertEqual(row['availability'], 'database')
        self.assertEqual(row['candidates'], ['しく'])

    def test_all_mode_returns_rows_beyond_page_size(self):
        response = self.client.get('/api/admin-console/kanji-distractors/', {'all': 1, 'page_size': 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data['results']), 2)
        self.assertIsNone(response.data['next'])

    def test_database_scan_keeps_unknown_source_unprocessed(self):
        self.card.front_reading = 'ああああ'
        self.card.save(update_fields=['front_reading'])
        response = self.client.get('/api/admin-console/kanji-distractors/', {
            'deck': self.deck.pk, 'pipeline': PIPELINES[0], 'assess_database': 1,
        })
        self.assertEqual(response.status_code, 200)
        row = response.data['results'][0]
        self.assertEqual(row['state'], 'unprocessed')
        self.assertEqual(row['availability'], 'missing')
        self.assertEqual(row['valid_count'], 0)

    def test_reverse_database_readiness_uses_required_versions_and_no_writes(self):
        from types import SimpleNamespace
        version = resolve_required_version(self.card, PIPELINES[1])
        with patch('api.admin_kanji.hk.precompute_card', return_value=SimpleNamespace(
                ready=True, candidate_values=('敷く', '聞く', '行く'))) as build:
            response = self.client.get('/api/admin-console/kanji-distractors/', {
                'deck': self.deck.pk, 'pipeline': PIPELINES[1], 'assess_database': 1,
            })
        self.assertEqual(response.data['statistics']['database_ready'], 1)
        options = build.call_args.kwargs
        self.assertTrue(options['dry_run'])
        self.assertFalse(options['allow_ai'])
        self.assertEqual(options['ranker_version'] + ':' + options['validation_version'], version)

    def test_explicit_scan_reuses_stale_saved_answers_for_both_directions(self):
        from types import SimpleNamespace
        from api.services.kanji_review import publish
        for pipeline, values in zip(PIPELINES, [['しく', 'きく', 'いく'], ['敷く', '聞く', '行く']]):
            validation, specs, target = validate_candidates(self.card, pipeline, values)
            self.assertTrue(validation['valid'])
            publish(self.card, SimpleNamespace(pipeline=pipeline), specs, target)
        kh.mark_deck_for_rebuild(self.deck.pk)
        endpoint = '/api/admin-console/kanji-distractors/'
        before = self.client.get(endpoint, {'deck': self.deck.pk, 'recheck': 1})
        self.assertEqual([row['valid_count'] for row in before.data['results']], [0, 0])
        with patch('api.services.reading_distractors.precompute_card') as generate:
            response = self.client.post(endpoint + f'?deck={self.deck.pk}')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['reused_count'], 2)
        self.assertEqual(response.data['results'], [])
        self.assertEqual(response.data['statistics']['resolved'], 2)
        generate.assert_not_called()
        self.assertFalse(KanjiDistractorReview.objects.filter(card=self.card).exists())
        choices = kh.get_prepared_reading_choices(self.card, increment_usage=False,
                                                 validation_version=resolve_required_version(self.card, PIPELINES[0]))
        self.assertEqual({item['text'] for item in choices}, {'しく', 'きく', 'いく'})
        session = LearnSession.objects.create(user=self.user, deck=self.deck)
        choices = hk.get_prepared_choices(session, self.card, increment_usage=False)
        self.assertIsNotNone(choices)
        self.assertTrue(hk.validate_prepared_choice_snapshot(self.card, choices))
        again = self.client.post(endpoint + f'?deck={self.deck.pk}')
        self.assertEqual(again.data['reused_count'], 0)

    def test_scan_does_not_reuse_invalid_saved_answers_or_approve_drafts(self):
        from types import SimpleNamespace
        from api.services.kanji_review import publish
        values = ['しく', 'きく', 'いく']
        _, specs, target = validate_candidates(self.card, PIPELINES[0], values)
        publish(self.card, SimpleNamespace(pipeline=PIPELINES[0]), specs, target)
        self.post('save', candidates=['ああ', 'いい', 'うう'])
        kh.mark_deck_for_rebuild(self.deck.pk)
        pool = ReadingDistractorSet.objects.get(card=self.card)
        pool.assignments.filter(position=0).update(distractor_reading='ひく')
        response = self.client.post('/api/admin-console/kanji-distractors/' +
                                    f'?deck={self.deck.pk}&pipeline={PIPELINES[0]}')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['reused_count'], 0)
        self.assertEqual(response.data['results'][0]['state'], 'pending_review')
        pool.refresh_from_db()
        self.assertEqual(pool.status, 'queued')
        review = KanjiDistractorReview.objects.get(card=self.card, pipeline=PIPELINES[0])
        self.assertEqual(review.approved_candidates, [])
        self.assertEqual(review.candidates, ['ああ', 'いい', 'うう'])

    def test_manual_draft_approve_and_force_precompute_both_directions(self):
        for pipeline, candidates in zip(PIPELINES, [['しく', 'きく', 'いく'], ['敷く', '聞く', '行く']]):
            with self.subTest(pipeline=pipeline):
                saved = self.post('save', pipeline, candidates=candidates)
                self.assertEqual(saved.status_code, 200, saved.data)
                self.assertTrue(saved.data['validation']['valid'], saved.data['validation'])
                review = KanjiDistractorReview.objects.get(card=self.card, pipeline=pipeline)
                self.assertEqual(review.approved_candidates, [])
                approved = self.post('approve', pipeline)
                self.assertEqual(approved.status_code, 200, approved.data)
                if pipeline == PIPELINES[0]:
                    choices = kh.get_prepared_reading_choices(self.card, increment_usage=False,
                                                              validation_version=resolve_required_version(self.card, pipeline))
                    self.assertEqual({x['text'] for x in choices}, set(candidates))
                    result = kh.precompute_card(self.card, force=True)
                    self.assertTrue(result.ready)
                    self.assertEqual(set(self.card.reading_distractor_set.assignments.values_list('distractor_reading', flat=True)), set(candidates))
                else:
                    session = LearnSession.objects.create(user=self.user, deck=self.deck)
                    choices = hk.get_prepared_choices(session, self.card, increment_usage=False)
                    self.assertIsNotNone(choices)
                    self.assertTrue(hk.validate_prepared_choice_snapshot(self.card, choices))
                    self.assertEqual({x['text'] for x in choices['choices']}, set(candidates + [self.card.front_content]))
                    self.assertTrue(hk.precompute_card(self.card, force=True).ready)
                    self.assertEqual(set(self.card.hiragana_kanji_distractor_set.candidates.values_list('display_text', flat=True)), set(candidates))
                review.refresh_from_db()
                self.assertEqual(review.reviewed_by, self.staff)
                self.assertEqual(list(review.events.values_list('action', flat=True)), ['save', 'approve'])

    def test_bulk_manual_apply_publishes_multiple_cards_in_one_request(self):
        second = Card.objects.create(
            deck=self.deck, front_content='聞く', front_reading='きく', back_content='nghe'
        )
        listing = self.client.get('/api/admin-console/kanji-distractors/', {
            'deck': self.deck.pk, 'pipeline': PIPELINES[0], 'page_size': 100,
        })
        self.assertEqual(listing.status_code, 200)
        rows = {row['card_id']: row for row in listing.data['results']}
        self.assertEqual(rows[self.card.pk]['revision'], 0)
        self.assertEqual(rows[self.card.pk]['candidates'], [])
        response = self.client.post('/api/admin-console/kanji-distractors/bulk/', {
            'deck_id': self.deck.pk,
            'items': [
                {
                    'card_id': self.card.pk,
                    'pipeline': PIPELINES[0],
                    'revision': rows[self.card.pk]['revision'],
                    'content_version': rows[self.card.pk]['content_version'],
                    'candidates': ['しく', 'きく', 'いく'],
                },
                {
                    'card_id': second.pk,
                    'pipeline': PIPELINES[0],
                    'revision': rows[second.pk]['revision'],
                    'content_version': rows[second.pk]['content_version'],
                    'candidates': ['ひく', 'しく', 'いく'],
                },
            ],
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['applied'], 2)
        self.assertEqual(
            KanjiDistractorReview.objects.filter(status='approved').count(), 2
        )
        for card in (self.card, second):
            card.refresh_from_db()
            self.assertEqual(
                len(kh.get_prepared_reading_choices(
                    card, increment_usage=False,
                    validation_version=resolve_required_version(card, PIPELINES[0]),
                )),
                3,
            )

    def test_bulk_manual_apply_is_atomic_when_one_row_is_invalid(self):
        second = Card.objects.create(
            deck=self.deck, front_content='聞く', front_reading='きく', back_content='nghe'
        )
        listing = self.client.get('/api/admin-console/kanji-distractors/', {
            'deck': self.deck.pk, 'pipeline': PIPELINES[0], 'page_size': 100,
        })
        rows = {row['card_id']: row for row in listing.data['results']}
        response = self.client.post('/api/admin-console/kanji-distractors/bulk/', {
            'deck_id': self.deck.pk,
            'items': [
                {
                    'card_id': self.card.pk, 'pipeline': PIPELINES[0], 'revision': 0,
                    'content_version': rows[self.card.pk]['content_version'],
                    'candidates': ['しく', 'きく', 'いく'],
                },
                {
                    'card_id': second.pk, 'pipeline': PIPELINES[0], 'revision': 0,
                    'content_version': rows[second.pk]['content_version'],
                    'candidates': ['きく', 'きく', ''],
                },
            ],
        }, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(KanjiDistractorReview.objects.exists())
        self.assertFalse(ReadingDistractorSet.objects.exists())

    def test_duplicates_are_advisory_but_stale_drafts_still_conflict(self):
        self.assertEqual(self.post('save', candidates=['ひく', 'しく', 'しく']).status_code, 200)
        response = self.post('approve')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.data['validation']['valid'])
        self.assertTrue(any('Cảnh báo:' in error for error in response.data['validation']['errors']))
        self.assertFalse(ReadingDistractorSet.objects.filter(card=self.card).exists())
        self.post('save', candidates=['しく', 'きく', 'いく'])
        Card.objects.filter(pk=self.card.pk).update(back_content='changed')
        self.card.refresh_from_db()
        self.assertEqual(self.post('approve').status_code, 409)

    def test_two_editors_do_not_overwrite(self):
        version = content_version(self.card, PIPELINES[0])
        body = dict(action='save', revision=0, content_version=version, candidates=['しく'])
        self.assertEqual(self.client.post(self.url(), body, format='json').status_code, 200)
        body['candidates'] = ['きく']
        self.assertEqual(self.client.post(self.url(), body, format='json').status_code, 409)
        self.assertEqual(KanjiDistractorReview.objects.get(card=self.card).candidates, ['しく'])

    def test_removed_editorial_actions_are_rejected(self):
        for action in ('validate', 'reject'):
            with self.subTest(action=action):
                self.assertEqual(self.post(action).status_code, 400)
        self.assertFalse(KanjiDistractorReview.objects.filter(card=self.card).exists())

    def test_correct_alternate_and_script_rejected(self):
        for pipeline, values in [(PIPELINES[0], ['ヒク', '漢字', 'ひく']), (PIPELINES[1], ['引く', 'しく', '聞く'])]:
            result, _, _ = validate_candidates(self.card, pipeline, values)
            self.assertFalse(result['valid'])

    def test_admin_can_apply_source_and_quality_warnings_and_use_both_quiz_directions(self):
        from api.services.learn import build_question, grade_question
        from api.services.learn_choice_ids import public_correct_choice_id

        self.card.front_content, self.card.front_reading = '偽', 'にせ'
        self.card.save()
        cases = [
            (PIPELINES[0], ['みせ', 'くせ', 'あせ'], LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE),
            (PIPELINES[1], ['東洋', '西洋', '国籍'], LearnQuestion.QuestionType.READING_TO_KANJI),
        ]
        for pipeline, values, question_type in cases:
            with self.subTest(pipeline=pipeline):
                saved = self.post('save', pipeline, candidates=values)
                self.assertFalse(saved.data['validation']['valid'])
                self.assertTrue(saved.data['validation']['source_error'])
                response = self.post('approve', pipeline)
                self.assertEqual(response.status_code, 200, response.data)
                self.assertFalse(response.data['validation']['valid'])  # Warnings remain visible.
                self.assertEqual(response.data['approved_candidates'], values)
                session = LearnSession.objects.create(
                    user=self.user, deck=self.deck, enabled_question_types=[question_type], total_cards=1,
                )
                LearnSessionCard.objects.create(session=session, card=self.card, queue_position=0)
                question = build_question(session)
                self.assertEqual(question.question_type, question_type)
                correct = self.card.front_reading if pipeline == PIPELINES[0] else self.card.front_content
                self.assertEqual({c['text'] for c in question.choices}, set([correct, *values]))
                # Saving another draft must not change the approved set.
                self.post('save', pipeline, candidates=['draft'])
                self.assertEqual(build_question(session).pk, question.pk)
                graded = grade_question(session=session, question_id=question.pk,
                                        selected_choice_id=public_correct_choice_id(question))
                self.assertTrue(graded.is_correct)
                precompute = kh.precompute_card if pipeline == PIPELINES[0] else hk.precompute_card
                self.assertTrue(precompute(self.card, force=True).ready)
                detail = self.client.get(self.url(pipeline))
                self.assertEqual(detail.data['current'], values)
                self.assertEqual(detail.data['valid_count'], 3)

    def test_bulk_quality_warnings_do_not_block_and_are_returned(self):
        values = ['とうきょう', 'とうこう', 'せいゆう']
        response = self.client.post('/api/admin-console/kanji-distractors/bulk/', {
            'deck_id': self.deck.pk,
            'items': [{
                'card_id': self.card.pk, 'pipeline': PIPELINES[0], 'revision': 0,
                'content_version': content_version(self.card, PIPELINES[0]), 'candidates': values,
            }],
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['applied'], 1)
        self.assertFalse(response.data['items'][0]['validation']['valid'])
        self.assertEqual([c['text'] for c in kh.get_prepared_reading_choices(
            self.card, validation_version=resolve_required_version(self.card, PIPELINES[0]),
        )], values)

    def test_admin_bulk_can_override_answer_collision_warnings_in_both_directions(self):
        from api.services.learn import build_question

        for pipeline, values, question_type in [
            (PIPELINES[0], ['ひく', 'しく', 'しく'], LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE),
            (PIPELINES[1], ['引く', '敷く', '敷く'], LearnQuestion.QuestionType.READING_TO_KANJI),
        ]:
            with self.subTest(pipeline=pipeline):
                response = self.client.post('/api/admin-console/kanji-distractors/bulk/', {
                    'deck_id': self.deck.pk,
                    'items': [{
                        'card_id': self.card.pk, 'pipeline': pipeline, 'revision': 0,
                        'content_version': content_version(self.card, pipeline), 'candidates': values,
                    }],
                }, format='json')
                self.assertEqual(response.status_code, 200, response.data)
                self.assertFalse(response.data['items'][0]['validation']['valid'])
                self.assertTrue(any('Cảnh báo:' in message
                                    for message in response.data['items'][0]['validation']['errors']))
                session = LearnSession.objects.create(
                    user=self.user, deck=self.deck, enabled_question_types=[question_type], total_cards=1,
                )
                LearnSessionCard.objects.create(session=session, card=self.card, queue_position=0)
                question = build_question(session)
                self.assertEqual(question.question_type, question_type)
                correct = self.card.front_reading if pipeline == PIPELINES[0] else self.card.front_content
                self.assertCountEqual([choice['text'] for choice in question.choices], [correct, *values])
                self.assertEqual(build_question(session).pk, question.pk)

    def test_dictionary_alternate_answer_collision_does_not_block_admin(self):
        from api.services.kanji_review import manual_errors

        self.card.front_content, self.card.front_reading = '合う', 'あう'
        values = ['まう', 'かう', 'おう']
        self.assertEqual(manual_errors(self.card, PIPELINES[0], values, ['あう', 'おう']), [])
        self.card.save()
        validation, specs, target = validate_candidates(self.card, PIPELINES[0], values)
        validation.update(valid=False, accepted_answers=['あう', 'おう'])
        validation['items'][2]['error'] = 'duplicate'
        with patch('api.admin_kanji.validate_candidates', return_value=(validation, specs, target)):
            self.post('save', candidates=values)
            response = self.post('approve')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['approved_candidates'], values)
        self.assertEqual([choice['text'] for choice in kh.get_prepared_reading_choices(
            self.card, validation_version=resolve_required_version(self.card, PIPELINES[0]),
        )], values)

    def test_manual_approval_replaces_pending_source_invalid_fallback(self):
        from api.services.learn import build_question

        self.card.front_content, self.card.front_reading = '偽', 'にせ'
        self.card.save()
        session = LearnSession.objects.create(
            user=self.user, deck=self.deck,
            enabled_question_types=[LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE], total_cards=1,
        )
        LearnSessionCard.objects.create(session=session, card=self.card, queue_position=0)
        old = build_question(session)
        self.assertEqual(old.question_type, LearnQuestion.QuestionType.WRITTEN)
        self.post('save', candidates=['みせ', 'くせ', 'あせ'])
        self.assertEqual(self.post('approve').status_code, 200)
        new = build_question(session)
        self.assertNotEqual(old.pk, new.pk)
        self.assertEqual(new.question_type, LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE)

    def test_issued_manual_questions_survive_reapproval_but_stale_approvals_are_not_reused(self):
        from api.services.kanji_review import approved_manual_values
        from api.services.learn import build_question

        for pipeline, values, replacements, question_type in [
            (PIPELINES[0], ['とうきょう', 'とうこう', 'せいゆう'], ['みせ', 'くせ', 'あせ'],
             LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE),
            (PIPELINES[1], ['東洋', '西洋', '国籍'], ['国', '東', '西'], LearnQuestion.QuestionType.READING_TO_KANJI),
        ]:
            with self.subTest(pipeline=pipeline):
                self.post('save', pipeline, candidates=values)
                self.assertEqual(self.post('approve', pipeline).status_code, 200)
                session = LearnSession.objects.create(
                    user=self.user, deck=self.deck, enabled_question_types=[question_type], total_cards=1,
                )
                LearnSessionCard.objects.create(session=session, card=self.card, queue_position=0)
                issued = build_question(session)
                self.assertEqual(issued.question_type, question_type)
                self.post('save', pipeline, candidates=replacements)
                self.assertEqual(self.post('approve', pipeline).status_code, 200)
                self.assertEqual(build_question(session).pk, issued.pk)
                self.assertEqual(approved_manual_values(self.card, pipeline), replacements)
        self.card.back_content = 'Changed after approval'
        self.card.save()
        for pipeline in PIPELINES:
            self.assertEqual(approved_manual_values(self.card, pipeline), [])

    def test_reverse_manual_approval_replaces_pending_source_invalid_fallback(self):
        from api.services.learn import build_question

        self.card.front_content, self.card.front_reading = '偽', 'にせ'
        self.card.save()
        session = LearnSession.objects.create(
            user=self.user, deck=self.deck,
            enabled_question_types=[LearnQuestion.QuestionType.READING_TO_KANJI], total_cards=1,
        )
        LearnSessionCard.objects.create(session=session, card=self.card, queue_position=0)
        old = build_question(session)
        self.assertEqual(old.ambiguity_mode, 'fallback_written_kanji')
        self.post('save', PIPELINES[1], candidates=['偽', '東洋', '東洋'])
        self.assertEqual(self.post('approve', PIPELINES[1]).status_code, 200)
        new = build_question(session)
        self.assertNotEqual(old.pk, new.pk)
        self.assertEqual(new.question_type, LearnQuestion.QuestionType.READING_TO_KANJI)
