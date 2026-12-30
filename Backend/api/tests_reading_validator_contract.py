from django.test import SimpleTestCase

from api.services.reading_distractors import validate_reading_distractor


class ReadingDistractorValidatorContractTests(SimpleTestCase):
    def test_hiku_accepts_only_same_shape_and_vowel_group_candidates(self):
        seen = set()

        for candidate in ('しく', 'みく', 'にく'):
            with self.subTest(candidate=candidate):
                self.assertEqual(
                    validate_reading_distractor(
                        candidate,
                        correct_reading='ひく',
                        seen=seen,
                    ),
                    candidate,
                )
                seen.add(candidate)

        for candidate in ('つぐ', 'ごく', 'ひらく', 'しか', 'シク'):
            with self.subTest(candidate=candidate):
                self.assertIsNone(
                    validate_reading_distractor(
                        candidate,
                        correct_reading='ひく',
                    )
                )

    def test_nfkc_duplicates_are_rejected(self):
        self.assertIsNone(
            validate_reading_distractor(
                'にく',
                correct_reading='ひく',
                seen={'  にく  '},
            )
        )
