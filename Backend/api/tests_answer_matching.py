from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from api.services.answer_matching import (
    AnswerKind,
    AnswerSpec,
    build_answer_spec,
    extract_meaning_variants,
    match_answer,
    normalize_answer_key,
)


class AnswerNormalizationTests(SimpleTestCase):
    def test_normalization_is_nfkc_casefolded_and_punctuation_insensitive(self):
        self.assertEqual(normalize_answer_key('  ＢＵỒＮ,  '), 'buồn')
        self.assertEqual(normalize_answer_key('suy   sụp!'), 'suysụp')
        self.assertNotEqual(normalize_answer_key('buồn'), normalize_answer_key('buon'))
        self.assertNotEqual(normalize_answer_key('buồn'), normalize_answer_key('buồ'))

    def test_meaning_variants_remove_notes_examples_and_split_real_separators(self):
        self.assertEqual(
            set(extract_meaning_variants('Lõm - Buồn, suy sụp (tâm trạng); đổ/nước | thấp\nVD: câu ví dụ')),
            {'Lõm', 'Buồn', 'suy sụp', 'đổ', 'nước', 'thấp'},
        )
        self.assertIn('e-mail', extract_meaning_variants('e-mail, thư điện tử'))


class DeterministicAnswerMatcherTests(SimpleTestCase):
    def setUp(self):
        self.meaning = AnswerSpec(
            kind=AnswerKind.MEANING,
            language='Vietnamese',
            canonical_answer='Lõm - Buồn, suy sụp',
            accepted_variants=tuple(extract_meaning_variants('Lõm - Buồn, suy sụp')),
            question_direction='front_to_back',
        )
        self.vocabulary = AnswerSpec(
            kind=AnswerKind.VOCABULARY,
            language='Japanese',
            canonical_answer='根せる',
            accepted_variants=('根せる',),
            reading_variants=('ねせる',),
            question_direction='back_to_front',
        )

    def test_meaning_accepts_each_variant_canonical_and_multiple_valid_parts(self):
        for answer in ('lõm', 'BUỒN', 'suy sụp', 'Lõm - Buồn, suy sụp', 'buồn, suy sụp'):
            with self.subTest(answer=answer):
                self.assertTrue(match_answer(answer, self.meaning).is_correct)

    def test_meaning_rejects_wrong_partial_substring_and_mixed_valid_invalid_parts(self):
        for answer in ('vui', 'buồ', 'rất buồn', 'buồn, vui'):
            with self.subTest(answer=answer):
                self.assertFalse(match_answer(answer, self.meaning).is_correct)

    def test_vocabulary_accepts_full_kanji_hiragana_and_equivalent_katakana_only(self):
        self.assertEqual(match_answer('根せる', self.vocabulary).method, 'canonical')
        self.assertEqual(match_answer('ねせる', self.vocabulary).method, 'reading')
        self.assertEqual(match_answer('ネセル', self.vocabulary).method, 'reading')
        for answer in ('ねせ', '根', 'neseru'):
            self.assertFalse(match_answer(answer, self.vocabulary).is_correct)

    def test_reading_spec_rejects_kanji_and_accepts_equivalent_kana(self):
        reading = AnswerSpec(
            kind=AnswerKind.READING,
            language='Japanese',
            canonical_answer='つぶす',
            accepted_variants=(),
            reading_variants=('つぶす',),
            question_direction='front_to_back',
        )
        self.assertTrue(match_answer('ツブス', reading).is_correct)
        self.assertFalse(match_answer('潰す', reading).is_correct)

    @override_settings(ANSWER_MATCH_AI_ENABLED=False)
    @patch('api.services.answer_matching._call_ai_matcher')
    def test_feature_disabled_and_deterministic_success_do_not_call_ai(self, ai_matcher):
        self.assertTrue(match_answer('buồn', self.meaning).is_correct)
        self.assertFalse(match_answer('u sầu', self.meaning).is_correct)
        ai_matcher.assert_not_called()

    @override_settings(ANSWER_MATCH_MODE='hybrid', ANSWER_MATCH_AI_ENABLED=True)
    @patch('api.services.answer_matching._call_ai_matcher')
    def test_deterministic_success_never_calls_enabled_ai(self, ai_matcher):
        self.assertTrue(match_answer('buồn', self.meaning).is_correct)
        ai_matcher.assert_not_called()

    @override_settings(ANSWER_MATCH_MODE='hybrid', ANSWER_MATCH_AI_ENABLED=True, ANSWER_MATCH_AI_MIN_CONFIDENCE=0.95)
    @patch('api.services.answer_matching._call_ai_matcher')
    def test_ai_accepts_only_high_confidence_equivalent_and_uses_cache(self, ai_matcher):
        ai_matcher.return_value = {
            'equivalent': True, 'relation': 'equivalent', 'confidence': 0.97,
            'matched_variant': 'buồn', 'reason_code': 'synonym',
        }
        first = match_answer('u sầu', self.meaning)
        second = match_answer('u sầu', self.meaning)
        self.assertTrue(first.is_correct)
        self.assertEqual(first.method, 'ai')
        self.assertTrue(second.is_correct)
        ai_matcher.assert_called_once()

    @override_settings(ANSWER_MATCH_MODE='hybrid', ANSWER_MATCH_AI_ENABLED=True, ANSWER_MATCH_AI_MIN_CONFIDENCE=0.95, ANSWER_MATCH_AI_CACHE_ENABLED=False)
    @patch('api.services.answer_matching._call_ai_matcher')
    def test_ai_related_low_confidence_and_failure_fail_closed(self, ai_matcher):
        for payload in (
            {'equivalent': True, 'relation': 'equivalent', 'confidence': 0.94},
            {'equivalent': False, 'relation': 'related', 'confidence': 0.99},
            {'equivalent': False, 'relation': 'broader', 'confidence': 0.99},
            {'equivalent': False, 'relation': 'narrower', 'confidence': 0.99},
            TimeoutError(),
            ValueError('invalid json'),
        ):
            ai_matcher.side_effect = payload if isinstance(payload, Exception) else None
            ai_matcher.return_value = None if isinstance(payload, Exception) else payload
            self.assertFalse(match_answer('u sầu', self.meaning).is_correct)


class AnswerSpecBuilderTests(SimpleTestCase):
    def test_direction_selects_meaning_vocabulary_or_reading(self):
        class Deck:
            front_lang = 'Japanese'
            back_lang = 'Vietnamese'

        class Card:
            deck = Deck()
            front_content = '根せる'
            front_reading = 'ねせる'
            back_content = 'Lõm - Buồn, suy sụp'

        self.assertEqual(build_answer_spec(Card(), 'front_to_back', 'written').kind, AnswerKind.MEANING)
        reverse = build_answer_spec(Card(), 'back_to_front', 'written')
        self.assertEqual(reverse.kind, AnswerKind.VOCABULARY)
        self.assertIn('ねせる', reverse.reading_variants)
        reading = build_answer_spec(Card(), 'front_to_back', 'reading')
        self.assertEqual(reading.kind, AnswerKind.READING)
        self.assertNotIn('根せる', reading.reading_variants)
