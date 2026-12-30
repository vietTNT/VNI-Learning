from datetime import timedelta
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from api.models import Card, KanjiDistractorReview, ReadingDistractorSet
from api.services.kanji_review import PIPELINES, content_version
from api.services.kanji_review_ai import process_next_review
from api import tests_admin_kanji


class KanjiAIQueueTests(TestCase):
    setUpTestData = classmethod(tests_admin_kanji.AdminKanjiTests.setUpTestData.__func__)
    setUp = tests_admin_kanji.AdminKanjiTests.setUp
    url = tests_admin_kanji.AdminKanjiTests.url
    post = tests_admin_kanji.AdminKanjiTests.post

    def test_ai_permissions_and_duplicate_request(self):
        for user in (None, self.user):
            self.client.force_authenticate(user)
            self.assertIn(self.post('ai').status_code, (401, 403))
            self.assertIn(self.client.post('/api/admin-console/kanji-distractors/ai/', {}, format='json').status_code, (401, 403))
            self.assertIn(self.client.get('/api/admin-console/kanji-distractors/ai/').status_code, (401, 403))
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.post('ai').status_code, 202)
        request_id = KanjiDistractorReview.objects.get().ai_request_id
        self.assertEqual(self.post('ai').status_code, 409)
        self.assertEqual(KanjiDistractorReview.objects.get().ai_request_id, request_id)

    @patch('api.services.kanji_review_ai.get_provider')
    def test_worker_validates_suggestions_and_preserves_draft_and_pool(self, provider):
        provider.return_value = Mock(last_trace=[], generate_distractors=Mock(return_value=[
            {'text': text} for text in ['ひく', 'しく', 'しく', 'きく', 'いく']]))
        self.post('save', candidates=['しく'])
        before = KanjiDistractorReview.objects.get().content_version
        self.assertEqual(self.post('ai').status_code, 202)
        self.assertTrue(process_next_review())
        review = KanjiDistractorReview.objects.get()
        self.assertEqual(review.ai_status, 'completed')
        self.assertEqual(review.candidates, ['しく'])
        self.assertEqual(review.content_version, before)
        self.assertEqual([item['text'] for item in review.ai_candidates if item['valid']], ['しく', 'きく', 'いく'])
        self.assertFalse(ReadingDistractorSet.objects.filter(card=self.card).exists())
        self.assertFalse(process_next_review())

    @patch('api.services.kanji_review_ai.get_provider')
    def test_provider_error_is_redacted_and_retry_is_explicit(self, provider):
        provider.side_effect = RuntimeError('secret-token https://private.example')
        self.post('ai')
        process_next_review()
        review = KanjiDistractorReview.objects.get()
        self.assertEqual(review.ai_status, 'failed')
        self.assertNotIn('secret-token', review.ai_error)
        self.assertFalse(process_next_review())
        self.assertEqual(self.post('ai').status_code, 202)

    @patch('api.services.kanji_review_ai.get_provider')
    def test_source_changed_during_call_discards_result(self, provider):
        def generate(**kwargs):
            Card.objects.filter(pk=self.card.pk).update(back_content='changed')
            return [{'text': 'しく'}]
        provider.return_value = Mock(last_trace=[], generate_distractors=generate)
        self.post('ai')
        process_next_review()
        review = KanjiDistractorReview.objects.get()
        self.assertEqual(review.ai_status, 'failed')
        self.assertEqual(review.ai_candidates, [])

    @patch('api.services.kanji_review_ai.get_provider')
    def test_manual_save_during_call_wins(self, provider):
        def generate(**kwargs):
            self.post('save', candidates=['きく'])
            return [{'text': 'しく'}]
        provider.return_value = Mock(last_trace=[], generate_distractors=generate)
        self.post('ai')
        process_next_review()
        review = KanjiDistractorReview.objects.get()
        self.assertEqual(review.candidates, ['きく'])
        self.assertEqual(review.ai_status, '')

    def test_bulk_queue_and_status_and_conflicts_are_atomic(self):
        second = Card.objects.create(deck=self.deck, front_content='聞く', front_reading='きく')
        endpoint = '/api/admin-console/kanji-distractors/ai/'
        items = [dict(card_id=card.pk, pipeline=PIPELINES[0], revision=0,
                      content_version=content_version(card, PIPELINES[0])) for card in (self.card, second)]
        bad_items = [items[0], {**items[1], 'content_version': 'old'}]
        self.assertEqual(self.client.post(endpoint, {'deck_id': self.deck.pk, 'items': bad_items}, format='json').status_code, 409)
        self.assertFalse(KanjiDistractorReview.objects.exists())
        response = self.client.post(endpoint, {'deck_id': self.deck.pk, 'items': items}, format='json')
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.data['queued'], 2)
        status = self.client.get(endpoint, {'deck': self.deck.pk, 'pipeline': PIPELINES[0]})
        self.assertEqual(len(status.data['results']), 2)
        self.assertTrue(all(row['ai_status'] == 'queued' for row in status.data['results']))

    def test_bulk_rejects_wrong_deck_duplicate_and_oversized_requests(self):
        item = dict(card_id=self.card.pk, pipeline=PIPELINES[0], revision=0,
                    content_version=content_version(self.card, PIPELINES[0]))
        for deck_id, items in ((self.deck.pk + 100, [item]), (self.deck.pk, [item, item]),
                               (self.deck.pk, [item] * 101)):
            response = self.client.post('/api/admin-console/kanji-distractors/ai/',
                                        {'deck_id': deck_id, 'items': items}, format='json')
            self.assertEqual(response.status_code, 400)
            self.assertFalse(KanjiDistractorReview.objects.exists())

    @patch('api.services.kanji_review_ai.get_provider')
    def test_changed_source_before_worker_does_not_call_api(self, provider):
        self.post('ai')
        Card.objects.filter(pk=self.card.pk).update(front_reading='changed')
        process_next_review()
        provider.assert_not_called()
        self.assertEqual(KanjiDistractorReview.objects.get().ai_status, 'failed')

    def test_expired_running_request_is_failed_without_automatic_api_retry(self):
        self.post('ai')
        KanjiDistractorReview.objects.update(ai_status='running', ai_started_at=timezone.now() - timedelta(minutes=31))
        with patch('api.services.kanji_review_ai.get_provider') as provider:
            self.assertFalse(process_next_review())
            provider.assert_not_called()
        self.assertEqual(KanjiDistractorReview.objects.get().ai_status, 'failed')

    @patch('api.management.commands.process_distractor_jobs.process_next_review', return_value=True)
    @patch('api.management.commands.process_distractor_jobs.process_next_deck_distractor_rebuild_job')
    def test_existing_worker_processes_admin_queue(self, deck_worker, review_worker):
        call_command('process_distractor_jobs', once=True)
        review_worker.assert_called_once()
        deck_worker.assert_not_called()
