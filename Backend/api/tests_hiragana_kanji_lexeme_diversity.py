import io
import json
import random
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from api.models import (
    Card,
    Deck,
    DistractorGenerationJob,
    HiraganaKanjiDistractorCandidate,
    HiraganaKanjiDistractorSet,
    LearnQuestion,
    LearnSession,
    LearnSessionCard,
    LexiconEntry,
    LexiconReading,
    LexiconWrittenForm,
    User,
)
from api.services.distractor_generation import (
    _claim_next_job,
    _current_algorithm_version,
    _current_determinate_result,
    card_fingerprint,
)
from api.services.hiragana_kanji_distractors import (
    ALGORITHM_VERSION,
    CandidateEvidence,
    INSUFFICIENT_DISTINCT_LEXEMES_ERROR,
    RANKER_VERSION,
    VALIDATION_VERSION,
    _select_diverse,
    active_jmdict_snapshot,
    get_prepared_choices,
    normalized_written_hash,
    precompute_card,
    prompt_fingerprint,
    resolve_target,
    validate_prepared_choice_snapshot,
)
from api.services.learn import build_question
from api.services.lexicon import normalize_reading, normalize_written
from api.services.reading_distractors import READING_VALIDATION_VERSION


FIXTURE = Path(__file__).resolve().parent / 'testdata' / 'jmdict_tiny.xml'


class HiraganaKanjiLexemeDiversityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command(
            'import_jmdict',
            str(FIXTURE),
            source_url='https://example.test/JMdict',
            stdout=io.StringIO(),
        )
        cls.user = User.objects.create_user(username='lexeme-diversity-owner')
        cls.deck = Deck.objects.create(
            user=cls.user,
            title='Lexeme diversity',
            front_lang='Japanese',
            back_lang='Vietnamese',
            level=Deck.Level.N2,
        )
        cls.card = Card.objects.create(
            deck=cls.deck,
            front_content='椅子',
            front_reading='いす',
            back_content='chair',
        )

    def _session(self, *extra_cards):
        session = LearnSession.objects.create(
            user=self.user,
            deck=self.deck,
            scope=LearnSession.Scope.ALL,
            direction=LearnSession.Direction.FRONT_TO_BACK,
            enabled_question_types=['reading_to_kanji'],
            total_cards=1 + len(extra_cards),
        )
        for position, card in enumerate((self.card, *extra_cards)):
            LearnSessionCard.objects.create(
                session=session,
                card=card,
                queue_position=position,
            )
        return session

    def _install_pool(self, specs, *, mode='reading_unique'):
        """Install individually safe rows; repeated labels share one JMdict entry."""
        snapshot = active_jmdict_snapshot()
        target, error = resolve_target(self.card, snapshot=snapshot)
        self.assertEqual(error, '')
        prepared, _ = HiraganaKanjiDistractorSet.objects.update_or_create(
            card=self.card,
            defaults={
                'target_entry': target.entry,
                'target_reading': target.reading,
                'target_sense': target.sense,
                'prompt_fingerprint': prompt_fingerprint(self.card, snapshot),
                'ambiguity_mode': mode,
                'accepted_orthographies': list(target.accepted_orthographies),
                'hint_snapshot': self.card.back_content,
                'source_dictionary_version': snapshot.source_version,
                'validation_version': VALIDATION_VERSION,
                'status': HiraganaKanjiDistractorSet.Status.COMPLETED,
                'last_error': '',
            },
        )
        prepared.candidates.all().delete()
        entries = {}
        rows = {}
        for index, spec in enumerate(specs):
            text = spec['text']
            label = spec['lexeme']
            entry = entries.get(label)
            if entry is None:
                entry = LexiconEntry.objects.create(
                    snapshot=snapshot,
                    entry_id=900000 + len(entries),
                    part_of_speech=['v5u'],
                    priority_score=1,
                )
                LexiconReading.objects.create(
                    entry=entry,
                    reading=spec.get('reading', 'あう'),
                    normalized_reading=normalize_reading(
                        spec.get('reading', 'あう'),
                    ),
                    mora_count=2,
                    is_hiragana=True,
                    is_eligible_distractor=True,
                    priority_score=1,
                )
                entries[label] = entry
            written = LexiconWrittenForm.objects.create(
                entry=entry,
                written_form=text,
                normalized_written_form=normalize_written(text),
                usage_labels=spec.get('usage_labels', []),
            )
            row = HiraganaKanjiDistractorCandidate.objects.create(
                distractor_set=prepared,
                source_type=spec.get(
                    'source_type',
                    HiraganaKanjiDistractorCandidate.SourceType.JMDICT,
                ),
                source_card=spec.get('source_card'),
                lexicon_written_form=written,
                display_text=text,
                normalized_text=normalize_written(text),
                normalized_text_hash=normalized_written_hash(text),
                candidate_group=spec.get('group', 'same_pos_and_level'),
                rank_score=spec.get('rank', 100 - index),
                rank_features=spec.get('features', {
                    'ranker_version': RANKER_VERSION,
                    'target_reading': 'いす',
                    'candidate_reading': 'あう',
                    'mora_edit_distance': 2,
                    'reading_edit_distance': 2,
                    'reading_length_delta': 0,
                    'phonological_similarity': 0.0,
                    'same_deck': False,
                    'quality_floor_pass': True,
                    'quality_floor_reason': 'mora_distance_at_most_2',
                }),
                validation_status=(
                    HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED
                ),
                validation_version=VALIDATION_VERSION,
                usage_count=spec.get('usage', 0),
            )
            rows[text] = row
        return prepared, rows

    @staticmethod
    def _selected_candidate_ids(snapshot):
        return [
            choice['_candidate_id']
            for choice in snapshot['choices']
            if choice.get('_candidate_id')
        ]

    def _selected_lexeme_ids(self, snapshot):
        return list(
            HiraganaKanjiDistractorCandidate.objects.filter(
                pk__in=self._selected_candidate_ids(snapshot),
            ).values_list('lexicon_written_form__entry_id', flat=True)
        )

    def test_card_920_like_pool_scans_past_alternate_spelling(self):
        _, rows = self._install_pool([
            {'text': '会う', 'lexeme': 'A', 'rank': 200, 'group': 'same_pos'},
            {'text': '逢う', 'lexeme': 'A', 'rank': 199, 'group': 'same_pos'},
            {'text': '沿う', 'lexeme': 'B', 'rank': 198, 'group': 'same_pos'},
            {'text': '吸う', 'lexeme': 'C', 'rank': 197, 'group': 'other'},
        ])

        snapshot = get_prepared_choices(
            self._session(),
            self.card,
            rng=random.Random(920),
            increment_usage=False,
        )

        selected = set(self._selected_candidate_ids(snapshot))
        self.assertEqual(len(self._selected_lexeme_ids(snapshot)), 3)
        self.assertEqual(len(set(self._selected_lexeme_ids(snapshot))), 3)
        self.assertEqual(len(selected & {rows['会う'].pk, rows['逢う'].pk}), 1)
        self.assertIn(rows['沿う'].pk, selected)
        self.assertIn(rows['吸う'].pk, selected)

    def test_card_938_like_pool_selects_one_spelling_per_lexeme(self):
        _, rows = self._install_pool([
            {'text': '見せる', 'lexeme': 'A', 'rank': 200},
            {'text': '観せる', 'lexeme': 'A', 'rank': 199},
            {'text': '寄せる', 'lexeme': 'B', 'rank': 198},
            {'text': '任せる', 'lexeme': 'C', 'rank': 197},
        ])

        snapshot = get_prepared_choices(
            self._session(),
            self.card,
            rng=random.Random(938),
            increment_usage=False,
        )

        selected = set(self._selected_candidate_ids(snapshot))
        self.assertEqual(len(set(self._selected_lexeme_ids(snapshot))), 3)
        self.assertEqual(len(selected & {rows['見せる'].pk, rows['観せる'].pk}), 1)

    def test_card_1127_like_single_lexeme_pool_falls_back(self):
        self._install_pool(
            [
                {'text': '延べる', 'lexeme': 'A'},
                {'text': '伸べる', 'lexeme': 'A'},
                {'text': '展べる', 'lexeme': 'A'},
            ],
            mode=HiraganaKanjiDistractorSet.AmbiguityMode.MEANING_REQUIRED,
        )

        session = self._session()
        snapshot = get_prepared_choices(
            session,
            self.card,
            rng=random.Random(1127),
            increment_usage=False,
        )
        determinate = _current_determinate_result(
            self.card,
            DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
        )

        self.assertIsNone(snapshot)
        self.assertTrue(determinate is None or not determinate.ready)
        with patch(
            'api.services.distractor_resolver.repair_hiragana_kanji_pool',
            return_value=False,
        ):
            question = build_question(session, rng=random.Random(1127))
        self.assertEqual(
            question.question_type,
            LearnQuestion.QuestionType.WRITTEN,
        )
        self.assertEqual(question.ambiguity_mode, 'fallback_written_kanji')
        self.assertEqual(question.choices, [])

    def test_precompute_tries_existing_meaning_mode_when_reading_pool_lacks_lexemes(self):
        _, rows = self._install_pool([
            {'text': '会う', 'lexeme': 'A'},
            {'text': '逢う', 'lexeme': 'A'},
            {'text': '会わす', 'lexeme': 'A'},
            {'text': '沿う', 'lexeme': 'B'},
            {'text': '吸う', 'lexeme': 'C'},
        ])

        def evidence(text):
            row = rows[text]
            return CandidateEvidence(
                written_form=row.lexicon_written_form,
                source_type=row.source_type,
                source_card_id=row.source_card_id,
                candidate_group=row.candidate_group,
                score=row.rank_score,
                features=row.rank_features,
            )

        reading_candidates = [
            evidence('会う'), evidence('逢う'), evidence('会わす'),
        ]
        meaning_candidates = [
            evidence('会う'), evidence('沿う'), evidence('吸う'),
        ]

        with patch(
            'api.services.hiragana_kanji_distractors._candidate_pool',
            side_effect=[
                (reading_candidates, {}),
                (meaning_candidates, {}),
            ],
        ) as candidate_pool:
            result = precompute_card(self.card, force=True, dry_run=True)

        self.assertEqual(candidate_pool.call_count, 2)
        self.assertTrue(result.ready)
        self.assertEqual(
            result.ambiguity_mode,
            HiraganaKanjiDistractorSet.AmbiguityMode.MEANING_REQUIRED,
        )

    def test_precompute_records_legitimate_fallback_for_three_same_lexeme_rows(self):
        _, rows = self._install_pool([
            {'text': '会う', 'lexeme': 'A'},
            {'text': '逢う', 'lexeme': 'A'},
            {'text': '会わす', 'lexeme': 'A'},
        ])
        candidates = [
            CandidateEvidence(
                written_form=row.lexicon_written_form,
                source_type=row.source_type,
                source_card_id=row.source_card_id,
                candidate_group=row.candidate_group,
                score=row.rank_score,
                features=row.rank_features,
            )
            for row in rows.values()
        ]

        with patch(
            'api.services.hiragana_kanji_distractors._candidate_pool',
            return_value=(candidates, {}),
        ) as candidate_pool:
            result = precompute_card(self.card, force=True, dry_run=True)

        self.assertEqual(candidate_pool.call_count, 2)
        self.assertFalse(result.ready)
        self.assertEqual(result.candidate_count, 3)
        self.assertEqual(result.error, INSUFFICIENT_DISTINCT_LEXEMES_ERROR)
        self.assertEqual(
            result.ambiguity_mode,
            HiraganaKanjiDistractorSet.AmbiguityMode.MEANING_REQUIRED,
        )

    def test_exactly_three_distinct_lexemes_emit_four_choices(self):
        self._install_pool([
            {'text': '会う', 'lexeme': 'A'},
            {'text': '沿う', 'lexeme': 'B'},
            {'text': '吸う', 'lexeme': 'C'},
        ])

        snapshot = get_prepared_choices(
            self._session(),
            self.card,
            rng=random.Random(3),
            increment_usage=False,
        )

        self.assertEqual(len(snapshot['choices']), 4)
        self.assertEqual(len({row['text'] for row in snapshot['choices']}), 4)
        self.assertEqual(len({row['choice_id'] for row in snapshot['choices']}), 4)
        self.assertEqual(len(self._selected_candidate_ids(snapshot)), 3)
        self.assertEqual(len(set(self._selected_lexeme_ids(snapshot))), 3)
        self.assertEqual(
            sum(
                row['choice_id'] == snapshot['correct_choice_id']
                for row in snapshot['choices']
            ),
            1,
        )

    def test_candidate_group_cap_is_preserved_with_lexeme_uniqueness(self):
        _, rows = self._install_pool([
            {'text': '会う', 'lexeme': 'A', 'rank': 200, 'group': 'crowded'},
            {'text': '沿う', 'lexeme': 'B', 'rank': 199, 'group': 'crowded'},
            {'text': '吸う', 'lexeme': 'C', 'rank': 198, 'group': 'crowded'},
            {'text': '結う', 'lexeme': 'D', 'rank': 100, 'group': 'diverse'},
        ])

        snapshot = get_prepared_choices(
            self._session(),
            self.card,
            rng=random.Random(6),
            increment_usage=False,
        )

        self.assertIn(rows['結う'].pk, self._selected_candidate_ids(snapshot))
        self.assertEqual(len(set(self._selected_lexeme_ids(snapshot))), 3)

    def test_existing_usage_and_session_relevance_choose_lexeme_representative(self):
        relevant_card = Card.objects.create(
            deck=self.deck,
            front_content='会う',
            front_reading='あう',
            back_content='meet',
        )
        _, rows = self._install_pool([
            {
                'text': '会う', 'lexeme': 'A', 'rank': 100, 'usage': 5,
                'source_type': HiraganaKanjiDistractorCandidate.SourceType.SAME_DECK,
                'source_card': relevant_card,
            },
            {'text': '逢う', 'lexeme': 'A', 'rank': 200, 'usage': 0},
            {'text': '沿う', 'lexeme': 'B', 'rank': 90},
            {'text': '吸う', 'lexeme': 'C', 'rank': 80},
        ])

        with_relevance = get_prepared_choices(
            self._session(relevant_card),
            self.card,
            rng=random.Random(7),
            increment_usage=False,
        )
        without_relevance = get_prepared_choices(
            self._session(),
            self.card,
            rng=random.Random(7),
            increment_usage=False,
        )

        self.assertIn(rows['会う'].pk, self._selected_candidate_ids(with_relevance))
        self.assertNotIn(rows['逢う'].pk, self._selected_candidate_ids(with_relevance))
        self.assertIn(rows['逢う'].pk, self._selected_candidate_ids(without_relevance))

    def test_fixed_seed_selection_is_deterministic(self):
        self._install_pool([
            {'text': '会う', 'lexeme': 'A'},
            {'text': '沿う', 'lexeme': 'B'},
            {'text': '吸う', 'lexeme': 'C'},
            {'text': '結う', 'lexeme': 'D'},
        ])
        session = self._session()

        first = get_prepared_choices(
            session,
            self.card,
            rng=random.Random(9),
            increment_usage=False,
        )
        second = get_prepared_choices(
            session,
            self.card,
            rng=random.Random(9),
            increment_usage=False,
        )

        self.assertEqual(
            self._selected_candidate_ids(first),
            self._selected_candidate_ids(second),
        )

    def test_base_lexeme_rank_is_order_and_usage_independent(self):
        prepared, _ = self._install_pool([
            {'text': '会う', 'lexeme': 'A', 'rank': 200, 'group': 'first'},
            {'text': '沿う', 'lexeme': 'B', 'rank': 190, 'group': 'first'},
            {'text': '吸う', 'lexeme': 'C', 'rank': 180, 'group': 'second'},
            {'text': '結う', 'lexeme': 'D', 'rank': 170, 'group': 'second'},
        ])
        rows = list(
            prepared.candidates.select_related('lexicon_written_form__entry')
        )
        first = _select_diverse(rows, rng=random.Random(1))
        for index, row in enumerate(rows):
            row.usage_count = 1000 - index
        second = _select_diverse(
            list(reversed(rows)),
            rng=random.Random(999),
        )

        identity = lambda selected: [
            row.lexicon_written_form.entry.entry_id for row in selected
        ]
        self.assertEqual(identity(first), identity(second))
        self.assertEqual(
            [row.rank_score for row in first],
            [200, 190, 180],
        )

    def test_runtime_skips_blocked_candidate_when_three_safe_lexemes_remain(self):
        _, rows = self._install_pool([
            {
                'text': '御試',
                'lexeme': 'marked',
                'rank': 300,
                'usage_labels': ['rK'],
            },
            {'text': '会う', 'lexeme': 'A', 'rank': 200, 'group': 'first'},
            {'text': '沿う', 'lexeme': 'B', 'rank': 190, 'group': 'first'},
            {'text': '吸う', 'lexeme': 'C', 'rank': 180, 'group': 'second'},
            {'text': '結う', 'lexeme': 'D', 'rank': 170, 'group': 'second'},
        ])

        snapshot = get_prepared_choices(
            self._session(),
            self.card,
            rng=random.Random(1),
            increment_usage=False,
        )

        selected = self._selected_candidate_ids(snapshot)
        self.assertNotIn(rows['御試'].pk, selected)
        self.assertEqual(
            set(selected),
            {rows['会う'].pk, rows['沿う'].pk, rows['吸う'].pk},
        )

    def test_runtime_falls_back_when_filter_leaves_fewer_than_three_lexemes(self):
        self._install_pool([
            {
                'text': '御試',
                'lexeme': 'marked',
                'rank': 300,
                'usage_labels': ['sK'],
            },
            {'text': '会う', 'lexeme': 'A', 'rank': 200},
            {'text': '沿う', 'lexeme': 'B', 'rank': 190},
        ])

        snapshot = get_prepared_choices(
            self._session(),
            self.card,
            rng=random.Random(1),
            increment_usage=False,
        )

        self.assertIsNone(snapshot)

    def test_filter_preserves_target_relative_safe_order_and_determinism(self):
        prepared, rows = self._install_pool([
            {
                'text': '御試',
                'lexeme': 'marked',
                'rank': 999,
                'usage_labels': ['io'],
            },
            {'text': '会う', 'lexeme': 'A', 'rank': 220, 'group': 'first'},
            {'text': '沿う', 'lexeme': 'B', 'rank': 210, 'group': 'first'},
            {'text': '吸う', 'lexeme': 'C', 'rank': 200, 'group': 'second'},
            {'text': '結う', 'lexeme': 'D', 'rank': 190, 'group': 'second'},
        ])
        candidates = list(
            prepared.candidates.select_related('lexicon_written_form__entry')
        )

        ascending = _select_diverse(candidates, rng=random.Random(1))
        descending = _select_diverse(
            list(reversed(candidates)),
            rng=random.Random(999),
        )

        identity = lambda selected: [row.pk for row in selected]
        expected = [rows['会う'].pk, rows['沿う'].pk, rows['吸う'].pk]
        self.assertEqual(identity(ascending), expected)
        self.assertEqual(identity(descending), expected)
        self.assertNotIn(rows['御試'].pk, identity(ascending))

    def test_snapshot_validator_rejects_blocked_orthography(self):
        _, rows = self._install_pool([
            {
                'text': '御試',
                'lexeme': 'A',
                'usage_labels': ['oK'],
            },
            {'text': '沿う', 'lexeme': 'B'},
            {'text': '吸う', 'lexeme': 'C'},
        ])
        payload = {
            'choices': [
                {
                    'choice_id': f'candidate-{row.pk}',
                    'text': row.display_text,
                    '_candidate_id': row.pk,
                }
                for row in rows.values()
            ] + [{'choice_id': 'correct', 'text': self.card.front_content}],
        }

        self.assertFalse(validate_prepared_choice_snapshot(self.card, payload))

    def test_deep_audit_reports_blocked_orthography_metrics(self):
        self._install_pool([
            {
                'text': '御試',
                'lexeme': 'marked',
                'rank': 300,
                'usage_labels': ['rK', 'sK'],
            },
            {'text': '会う', 'lexeme': 'A', 'rank': 200, 'group': 'first'},
            {'text': '沿う', 'lexeme': 'B', 'rank': 190, 'group': 'first'},
            {'text': '吸う', 'lexeme': 'C', 'rank': 180, 'group': 'second'},
        ])
        output = io.StringIO()

        call_command(
            'audit_distractor_pools',
            '--pipeline', 'hiragana_to_kanji',
            '--card-id', str(self.card.pk),
            stdout=output,
        )
        quality = json.loads(output.getvalue())['before'][
            'hiragana_to_kanji_quality'
        ]

        self.assertEqual(quality['blocked_orthography_candidate_count'], 1)
        self.assertEqual(quality['selected_blocked_orthography_count'], 0)
        self.assertEqual(quality['affected_pool_count'], 1)
        self.assertEqual(
            quality['blocked_orthography_breakdown'],
            {'rK': 1, 'sK': 1, 'io': 0, 'iK': 0, 'oK': 0},
        )

    def test_snapshot_validator_rejects_three_ids_from_only_two_lexemes(self):
        _, rows = self._install_pool([
            {'text': '会う', 'lexeme': 'A'},
            {'text': '逢う', 'lexeme': 'A'},
            {'text': '沿う', 'lexeme': 'B'},
            {'text': '吸う', 'lexeme': 'C'},
        ])
        candidate_rows = [rows['会う'], rows['逢う'], rows['沿う']]
        payload = {
            'choices': [
                {
                    'choice_id': f'candidate-{row.pk}',
                    'text': row.display_text,
                    '_candidate_id': row.pk,
                }
                for row in candidate_rows
            ] + [{'choice_id': 'correct', 'text': self.card.front_content}],
        }

        self.assertFalse(validate_prepared_choice_snapshot(self.card, payload))

    def test_deep_audit_reports_persisted_and_runtime_lexeme_metrics(self):
        self._install_pool([
            {'text': '会う', 'lexeme': 'A'},
            {'text': '逢う', 'lexeme': 'A'},
            {'text': '沿う', 'lexeme': 'B'},
            {'text': '吸う', 'lexeme': 'C'},
        ])
        output = io.StringIO()

        call_command(
            'audit_distractor_pools',
            '--pipeline', 'hiragana_to_kanji',
            '--card-id', str(self.card.pk),
            stdout=output,
        )
        report = json.loads(output.getvalue())['before']
        quality = report['hiragana_to_kanji_quality']

        self.assertEqual(quality['candidate_count'], 4)
        self.assertEqual(quality['distinct_candidate_lexeme_count'], 3)
        self.assertEqual(quality['runtime_selected_count'], 3)
        self.assertEqual(quality['runtime_distinct_lexeme_count'], 3)
        self.assertEqual(quality['duplicate_lexeme_final_choices'], 0)
        reuse = quality['exact_triple_reuse']
        self.assertEqual(reuse['total_selected_triples'], 1)
        self.assertEqual(reuse['unique_canonical_lexeme_triples'], 1)
        self.assertEqual(reuse['unique_spelling_triples'], 1)
        self.assertEqual(reuse['max_canonical_lexeme_reuse'], 1)
        self.assertEqual(len(reuse['top_canonical_lexeme_triples']), 1)
        components = quality['target_relative_score_components']
        self.assertEqual(components['selected_candidate_count'], 3)
        self.assertEqual(components['mora_edit_distance']['average'], 2.0)
        self.assertEqual(
            components['phonological_similarity']['average'],
            0.0,
        )
        floor = quality['target_relative_quality_floor']
        self.assertEqual(floor['selected_candidate_count'], 3)
        self.assertEqual(floor['pass_count'], 3)
        self.assertEqual(floor['fail_count'], 0)
        self.assertEqual(floor['missing_count'], 0)
        self.assertEqual(
            floor['reasons'],
            {'mora_distance_at_most_2': 3},
        )

    def test_deep_audit_rejects_completed_pool_with_one_distinct_lexeme(self):
        self._install_pool([
            {'text': '延べる', 'lexeme': 'A'},
            {'text': '伸べる', 'lexeme': 'A'},
            {'text': '展べる', 'lexeme': 'A'},
        ])
        output = io.StringIO()

        call_command(
            'audit_distractor_pools',
            '--pipeline', 'hiragana_to_kanji',
            '--card-id', str(self.card.pk),
            stdout=output,
        )
        report = json.loads(output.getvalue())['before']

        self.assertEqual(report['hiragana_to_kanji']['ready'], 0)
        self.assertIn(
            'insufficient_distinct_candidate_lexemes',
            report['invalid_records']['hiragana_to_kanji'][0]['violations'],
        )

    def test_ranker_and_queue_versions_track_runtime_selection_contract(self):
        self.assertEqual(VALIDATION_VERSION, '5')
        self.assertEqual(RANKER_VERSION, '5')
        self.assertEqual(ALGORITHM_VERSION, '5:5')
        self.assertEqual(READING_VALIDATION_VERSION, '8')
        self.assertEqual(
            _current_algorithm_version(
                DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
            ),
            ALGORITHM_VERSION,
        )

    def test_current_diverse_pool_terminalizes_legacy_ranker_job_without_replacement(self):
        self._install_pool([
            {'text': '会う', 'lexeme': 'A'},
            {'text': '沿う', 'lexeme': 'B'},
            {'text': '吸う', 'lexeme': 'C'},
        ])
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        legacy = DistractorGenerationJob.objects.create(
            card=self.card,
            pipeline=DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
            algorithm_version='4',
            fingerprint=card_fingerprint(
                self.card,
                pipeline=DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
                algorithm_version='4',
            ),
        )

        claimed = _claim_next_job()

        legacy.refresh_from_db()
        self.assertIsNone(claimed)
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(
            legacy.reason_code,
            'CURRENT_RESULT_ALREADY_DETERMINATE',
        )
        self.assertFalse(
            DistractorGenerationJob.objects.filter(
                card=self.card,
                pipeline=DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
                algorithm_version=ALGORITHM_VERSION,
            ).exists()
        )

    def test_prompt_fingerprint_changes_with_ranker_version(self):
        snapshot = active_jmdict_snapshot()
        baseline = prompt_fingerprint(
            self.card,
            snapshot,
            validation_version='5',
            ranker_version='5',
        )
        changed = prompt_fingerprint(
            self.card,
            snapshot,
            validation_version='5',
            ranker_version='future',
        )
        self.assertNotEqual(baseline, changed)

    def test_prompt_fingerprint_changes_with_validation_version(self):
        snapshot = active_jmdict_snapshot()
        baseline = prompt_fingerprint(
            self.card,
            snapshot,
            validation_version='5',
            ranker_version='5',
        )
        changed = prompt_fingerprint(
            self.card,
            snapshot,
            validation_version='future',
            ranker_version='5',
        )
        self.assertNotEqual(baseline, changed)
