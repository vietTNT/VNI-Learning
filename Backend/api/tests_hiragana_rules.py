from django.test import SimpleTestCase

from api.services.hiragana_rules import (
    dakuten_family,
    final_mora,
    is_sokuon_mora,
    is_valid_hiragana_reading,
    is_yoon_mora,
    mora_count,
    normalize_hiragana,
    parse_mora,
    vowel_group,
)


class HiraganaRulesTests(SimpleTestCase):
    def test_normalizes_unicode_and_whitespace_without_transliterating_katakana(self):
        self.assertEqual(normalize_hiragana('  か\u3099 く  '), 'がく')
        self.assertEqual(normalize_hiragana('ガク'), 'ガク')

    def test_accepts_basic_dakuten_and_handakuten_kana(self):
        for reading in ('あいうえお', 'かきくけこ', 'がぎぐげご', 'ざじずぜぞ', 'だぢづでど', 'ばびぶべぼ', 'ぱぴぷぺぽ'):
            with self.subTest(reading=reading):
                self.assertTrue(is_valid_hiragana_reading(reading))

    def test_parses_yoon_as_one_mora(self):
        self.assertEqual(parse_mora('べんきょう'), ('べ', 'ん', 'きょ', 'う'))
        self.assertTrue(is_yoon_mora('きょ'))
        self.assertEqual(mora_count('べんきょう'), 4)
        self.assertEqual(final_mora('べんきょう'), 'う')

    def test_parses_sokuon_as_a_mora(self):
        self.assertEqual(parse_mora('がっこう'), ('が', 'っ', 'こ', 'う'))
        self.assertTrue(is_sokuon_mora('っ'))
        self.assertEqual(mora_count('がっこう'), 4)

    def test_rejects_non_hiragana_and_malformed_small_kana(self):
        for reading in ('漢字', 'カナ', 'latin', 'ゃく', 'きゃっ', 'きっゃ'):
            with self.subTest(reading=reading):
                self.assertFalse(is_valid_hiragana_reading(reading))
                self.assertEqual(parse_mora(reading), ())

    def test_exposes_voicing_families_and_vowel_groups(self):
        self.assertEqual(dakuten_family('か'), frozenset({'か', 'が'}))
        self.assertEqual(dakuten_family('ば'), frozenset({'は', 'ば', 'ぱ'}))
        self.assertEqual(vowel_group('きょ'), 'o')
        self.assertEqual(vowel_group('ん'), 'special:ん')

    def test_accepts_real_readings_from_the_project_jmdict_fixture(self):
        for reading in ('あつかう', 'がっこう', 'べんきょう', 'じゅうぶん'):
            with self.subTest(reading=reading):
                self.assertTrue(is_valid_hiragana_reading(reading))
