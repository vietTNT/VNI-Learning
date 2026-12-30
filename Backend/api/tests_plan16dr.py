import importlib.util
import tempfile
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings

from api.ai.exceptions import UnsupportedAIProvider
from api.ai.service import get_provider
from api.models import (
    Card,
    Deck,
    DistractorGenerationJob,
    ReadingDistractorSet,
    User,
)
from api.services.distractor_generation import (
    enqueue_card_distractor_generation,
    process_next_distractor_generation_job,
)
from api.services.reading_distractors import PrecomputeResult
from api.services.vnext_candidate_expansion import expand_candidate_pool
from api.services.vnext_execution import (
    AIProviderBudget,
    CanaryExecutionContext,
    CanaryExecutionLease,
    CanaryExecutionLeaseError,
    ExecutionPolicyError,
    HIRAGANA_TO_KANJI,
    KANJI_TO_HIRAGANA,
    mixed_version_routing_report,
    resolve_required_version,
)
from api.services.vnext_rollback import (
    restore_canary_results,
    snapshot_canary_results,
    validate_rollback_snapshot,
)


_FORBIDDEN_GEMINI_ENV_NAMES = frozenset({'GEMINI_API_KEY', 'GEMINI_MODEL'})


def _environment_key_names(path):
    if not path.is_file():
        return set()
    return {
        line.split('=', 1)[0].strip()
        for line in path.read_text(
            encoding='utf-8', errors='replace',
        ).splitlines()
        if '=' in line and not line.lstrip().startswith('#')
    }


def _module_spec(module_name):
    try:
        return importlib.util.find_spec(module_name)
    except ModuleNotFoundError:
        return None


class StubProvider:
    provider_name = 'xkiro'

    def __init__(self, *batches):
        self.batches = list(batches)
        self.calls = []

    def generate_distractors(self, **kwargs):
        self.calls.append(kwargs)
        return self.batches.pop(0) if self.batches else []


def canary_context(*, allowed=(), budget=24, attempts=2):
    return CanaryExecutionContext.canary(
        run_id='PLAN16D-test',
        allowed_targets=allowed,
        version_overrides={
            KANJI_TO_HIRAGANA: '9',
            HIRAGANA_TO_KANJI: '6:6',
        },
        ai_enabled=True,
        max_ai_attempts_per_card=attempts,
        ai_budget=AIProviderBudget(max_calls=budget),
        provider_allowlist={'xkiro'},
        dry_run=True,
    )


class VersionRoutingPolicyTests(SimpleTestCase):
    def test_default_routes_frozen_versions_while_vnext_is_implemented(self):
        card = SimpleNamespace(pk=1000)

        self.assertEqual(resolve_required_version(card, KANJI_TO_HIRAGANA), '8')
        self.assertEqual(resolve_required_version(card, HIRAGANA_TO_KANJI), '5:5')

    def test_canary_routes_only_exact_card_and_pipeline(self):
        card = SimpleNamespace(pk=917)
        context = canary_context(allowed={(917, KANJI_TO_HIRAGANA)})

        self.assertEqual(
            resolve_required_version(card, KANJI_TO_HIRAGANA, context),
            '9',
        )
        self.assertEqual(
            resolve_required_version(card, HIRAGANA_TO_KANJI, context),
            '5:5',
        )
        self.assertEqual(
            resolve_required_version(SimpleNamespace(pk=918), KANJI_TO_HIRAGANA, context),
            '8',
        )

    def test_removing_canary_context_restores_frozen_default(self):
        card = SimpleNamespace(pk=917)
        context = canary_context(allowed={(917, KANJI_TO_HIRAGANA)})

        self.assertEqual(resolve_required_version(card, KANJI_TO_HIRAGANA, context), '9')
        self.assertEqual(resolve_required_version(card, KANJI_TO_HIRAGANA), '8')

    @override_settings(DISTRACTOR_VNEXT_CANARY_ROUTING={
        'run_id': 'PLAN16D-configured',
        'k2h_card_ids': [917],
        'h2k_card_ids': [918],
    })
    def test_server_side_configured_routing_is_exact_and_ai_off(self):
        self.assertEqual(resolve_required_version(917, KANJI_TO_HIRAGANA), '9')
        self.assertEqual(resolve_required_version(917, HIRAGANA_TO_KANJI), '5:5')
        self.assertEqual(resolve_required_version(918, HIRAGANA_TO_KANJI), '6:6')
        self.assertEqual(resolve_required_version(1000, KANJI_TO_HIRAGANA), '8')

    def test_15_canary_and_1029_frozen_cards_coexist_per_pipeline(self):
        card_ids = tuple(range(1, 1045))
        k2h_canary = set(card_ids[:15])
        h2k_canary = set(card_ids[15:30])

        report = mixed_version_routing_report(
            card_ids=card_ids,
            k2h_canary_ids=k2h_canary,
            h2k_canary_ids=h2k_canary,
        )

        self.assertEqual(report['kanji_to_hiragana'], {'8': 1029, '9': 15})
        self.assertEqual(report['hiragana_to_kanji'], {'5:5': 1029, '6:6': 15})
        self.assertEqual(report['non_canary_stale'], 0)
        self.assertEqual(report['routing_conflicts'], 0)


class AICanaryScopeBudgetTests(SimpleTestCase):
    def test_budget_is_thread_safe_and_call_25_is_denied(self):
        budget = AIProviderBudget(max_calls=24)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _index: budget.try_consume(), range(80)))

        self.assertEqual(sum(results), 24)
        self.assertEqual(budget.actual_calls, 24)
        self.assertFalse(budget.try_consume())

    def test_second_executor_for_same_run_is_denied(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with CanaryExecutionLease('PLAN16D-one', lock_directory=Path(temp_dir)):
                with self.assertRaises(CanaryExecutionLeaseError):
                    with CanaryExecutionLease('PLAN16D-one', lock_directory=Path(temp_dir)):
                        pass

    def test_live_ai_context_requires_matching_owned_lease(self):
        with self.assertRaises(ExecutionPolicyError):
            CanaryExecutionContext.canary(
                run_id='PLAN16D-live',
                allowed_targets={(917, KANJI_TO_HIRAGANA)},
                version_overrides={KANJI_TO_HIRAGANA: '9'},
                ai_enabled=True,
                provider_allowlist={'xkiro'},
                dry_run=False,
            )
        with tempfile.TemporaryDirectory() as temp_dir:
            with CanaryExecutionLease(
                'PLAN16D-live',
                lock_directory=Path(temp_dir),
            ) as lease:
                context = CanaryExecutionContext.canary(
                    run_id='PLAN16D-live',
                    allowed_targets={(917, KANJI_TO_HIRAGANA)},
                    version_overrides={KANJI_TO_HIRAGANA: '9'},
                    ai_enabled=True,
                    provider_allowlist={'xkiro'},
                    dry_run=False,
                    execution_lease=lease,
                )
                self.assertTrue(context.execution_lease.is_owned)

    @override_settings(DISTRACTOR_VNEXT_AI_ENABLED=True)
    def test_card_not_allowlisted_or_wrong_pipeline_performs_zero_calls(self):
        provider = StubProvider([{'text': 'safe'}])
        context = canary_context(allowed={(917, KANJI_TO_HIRAGANA)})

        for card_id, pipeline in (
            (918, KANJI_TO_HIRAGANA),
            (917, HIRAGANA_TO_KANJI),
        ):
            result = expand_candidate_pool(
                local_candidates=[], required_count=3, provider=provider,
                pipeline=pipeline, card_id=card_id, execution_context=context,
                prompt='注ぐ', correct_answer='つぐ', blacklist={'つぐ', 'そそぐ'},
                validator=lambda text, _seen: (text, ''), normalize=str,
            )
            self.assertEqual(result.ai_attempt_count, 0)
            self.assertEqual(result.rejection_reasons['ai_scope_denied'], 1)
        self.assertEqual(provider.calls, [])

    @override_settings(DISTRACTOR_VNEXT_AI_ENABLED=True)
    def test_local_sufficient_pool_never_consumes_budget(self):
        provider = StubProvider([{'text': 'unused'}])
        context = canary_context(allowed={(917, KANJI_TO_HIRAGANA)}, budget=1)

        result = expand_candidate_pool(
            local_candidates=['a', 'b', 'c'], required_count=3, provider=provider,
            pipeline=KANJI_TO_HIRAGANA, card_id=917, execution_context=context,
            prompt='注ぐ', correct_answer='つぐ', blacklist={'つぐ', 'そそぐ'},
            validator=lambda text, _seen: (text, ''), normalize=str,
        )

        self.assertEqual(result.ai_attempt_count, 0)
        self.assertEqual(context.ai_budget.actual_calls, 0)
        self.assertEqual(provider.calls, [])

    @override_settings(DISTRACTOR_VNEXT_AI_ENABLED=True)
    def test_total_budget_and_per_card_attempt_limit_are_hard(self):
        provider = StubProvider([], [], [])
        context = canary_context(
            allowed={(917, KANJI_TO_HIRAGANA), (918, KANJI_TO_HIRAGANA)},
            budget=2,
            attempts=2,
        )

        first = expand_candidate_pool(
            local_candidates=[], required_count=3, provider=provider,
            pipeline=KANJI_TO_HIRAGANA, card_id=917, execution_context=context,
            prompt='注ぐ', correct_answer='つぐ', blacklist={'つぐ', 'そそぐ'},
            validator=lambda text, _seen: (text, ''), normalize=str,
        )
        second = expand_candidate_pool(
            local_candidates=[], required_count=3, provider=provider,
            pipeline=KANJI_TO_HIRAGANA, card_id=918, execution_context=context,
            prompt='注ぐ', correct_answer='つぐ', blacklist={'つぐ', 'そそぐ'},
            validator=lambda text, _seen: (text, ''), normalize=str,
        )

        self.assertEqual(first.ai_attempt_count, 2)
        self.assertEqual(second.ai_attempt_count, 0)
        self.assertEqual(second.rejection_reasons['ai_budget_exhausted'], 1)
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(context.ai_budget.actual_calls, 2)

    @override_settings(DISTRACTOR_VNEXT_AI_ENABLED=False)
    def test_global_capability_off_denies_even_authorized_context(self):
        provider = StubProvider([{'text': 'safe'}])
        context = canary_context(allowed={(917, KANJI_TO_HIRAGANA)})

        result = expand_candidate_pool(
            local_candidates=[], required_count=3, provider=provider,
            pipeline=KANJI_TO_HIRAGANA, card_id=917, execution_context=context,
            prompt='注ぐ', correct_answer='つぐ', blacklist={'つぐ', 'そそぐ'},
            validator=lambda text, _seen: (text, ''), normalize=str,
        )

        self.assertEqual(result.rejection_reasons['ai_capability_disabled'], 1)
        self.assertEqual(provider.calls, [])


class GeminiEnvironmentContractTests(SimpleTestCase):
    def test_missing_backend_environment_file_is_valid(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / '.env'

            self.assertFalse(env_path.exists())
            self.assertEqual(_environment_key_names(env_path), set())

    def test_backend_environment_file_contains_no_gemini_keys(self):
        names = _environment_key_names(Path(settings.BASE_DIR) / '.env')

        self.assertTrue(_FORBIDDEN_GEMINI_ENV_NAMES.isdisjoint(names))

    def test_tracked_environment_templates_contain_no_gemini_keys(self):
        for filename in ('.env.example', '.env.production.example'):
            with self.subTest(filename=filename):
                names = _environment_key_names(Path(settings.BASE_DIR) / filename)
                self.assertTrue(_FORBIDDEN_GEMINI_ENV_NAMES.isdisjoint(names))

    @override_settings(
        AI_PROVIDER='failover',
        AI_TEXT_PROVIDER_ORDER=['xkiro'],
        AI_VISION_PROVIDER_ORDER=['nvidia'],
        AI_DISTRACTOR_PROVIDER_ORDER=['huggingface'],
    )
    def test_supported_provider_configuration_requires_no_gemini_settings(self):
        self.assertFalse(hasattr(settings, 'GEMINI_API_KEY'))
        self.assertFalse(hasattr(settings, 'GEMINI_MODEL'))
        for order in (
            settings.AI_TEXT_PROVIDER_ORDER,
            settings.AI_VISION_PROVIDER_ORDER,
            settings.AI_DISTRACTOR_PROVIDER_ORDER,
        ):
            self.assertNotIn('gemini', order)
        with self.assertRaises(UnsupportedAIProvider):
            get_provider('gemini')

    def test_gemini_sdk_dependencies_and_import_paths_are_absent(self):
        requirements = (Path(settings.BASE_DIR) / 'requirements.txt').read_text(
            encoding='utf-8', errors='replace',
        ).casefold()

        self.assertNotIn('google-generativeai', requirements)
        self.assertNotIn('google-genai', requirements)
        self.assertIsNone(_module_spec('google.generativeai'))
        self.assertIsNone(_module_spec('google.genai'))


class RollbackPolicyTests(SimpleTestCase):
    def test_snapshot_validation_requires_exact_target_set(self):
        snapshot = {
            'schema_version': 1,
            'targets': [{
                'card_id': 917,
                'pipeline': KANJI_TO_HIRAGANA,
                'parent': [],
                'children': [],
            }],
        }

        self.assertTrue(validate_rollback_snapshot(
            snapshot,
            {(917, KANJI_TO_HIRAGANA)},
        ))
        self.assertFalse(validate_rollback_snapshot(
            snapshot,
            {(918, KANJI_TO_HIRAGANA)},
        ))
        with self.assertRaises(PermissionError):
            restore_canary_results(
                snapshot,
                {(917, KANJI_TO_HIRAGANA)},
            )


@override_settings(
    DISTRACTOR_PRECOMPUTE_ENABLED=False,
    DISTRACTOR_LEXICON_PRECOMPUTE_ENABLED=True,
    DISTRACTOR_VNEXT_AI_ENABLED=True,
)
class VersionedJobRoutingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='plan16dr-jobs')
        self.deck = Deck.objects.create(
            user=self.user,
            title='Plan16DR',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.card = Card.objects.create(
            deck=self.deck,
            front_content='猫',
            front_reading='ねこ',
            back_content='cat',
        )
        DistractorGenerationJob.objects.all().delete()

    def test_default_jobs_are_frozen_and_canary_jobs_are_explicit(self):
        enqueue_card_distractor_generation(self.card)
        self.assertEqual(
            set(DistractorGenerationJob.objects.values_list(
                'algorithm_version', flat=True,
            )),
            {'8', '5:5'},
        )
        DistractorGenerationJob.objects.all().delete()
        context = canary_context(allowed={
            (self.card.pk, KANJI_TO_HIRAGANA),
            (self.card.pk, HIRAGANA_TO_KANJI),
        })
        enqueue_card_distractor_generation(
            self.card,
            execution_context=context,
        )
        self.assertEqual(
            set(DistractorGenerationJob.objects.values_list(
                'algorithm_version', flat=True,
            )),
            {'9', '6:6'},
        )

    def test_canary_job_executes_requested_version_without_silent_upgrade(self):
        context = canary_context(
            allowed={(self.card.pk, KANJI_TO_HIRAGANA)},
        )
        enqueue_card_distractor_generation(
            self.card,
            execution_context=context,
        )
        job = DistractorGenerationJob.objects.get(
            card=self.card,
            pipeline=KANJI_TO_HIRAGANA,
        )
        DistractorGenerationJob.objects.exclude(pk=job.pk).delete()
        result = PrecomputeResult(
            card_id=self.card.pk,
            ready=False,
            status='queued',
            error='insufficient_verified_distractors',
        )
        with patch(
            'api.services.distractor_generation.precompute_reading_distractors',
            return_value=result,
        ) as precompute:
            self.assertTrue(process_next_distractor_generation_job(
                execution_context=context,
            ))
        precompute.assert_called_once_with(
            self.card,
            force=True,
            allow_ai=True,
            validation_version='9',
            execution_context=context,
        )
        job.refresh_from_db()
        self.assertEqual(job.algorithm_version, '9')
        self.assertEqual(job.status, DistractorGenerationJob.Status.SUCCEEDED)

    def test_exact_snapshot_restore_does_not_touch_noncanary_card(self):
        other = Card.objects.create(
            deck=self.deck,
            front_content='犬',
            front_reading='いぬ',
            back_content='dog',
        )
        target_row = ReadingDistractorSet.objects.create(
            card=self.card,
            status=ReadingDistractorSet.Status.PAUSED,
            validation_version='8',
            correct_answer_fingerprint='frozen-target',
        )
        other_row = ReadingDistractorSet.objects.create(
            card=other,
            status=ReadingDistractorSet.Status.PAUSED,
            validation_version='8',
            correct_answer_fingerprint='frozen-other',
        )
        targets = {(self.card.pk, KANJI_TO_HIRAGANA)}
        snapshot = snapshot_canary_results(targets)
        target_row.validation_version = '9'
        target_row.correct_answer_fingerprint = 'canary'
        target_row.save()

        self.assertEqual(
            restore_canary_results(snapshot, targets, allow_write=True),
            1,
        )
        target_row.refresh_from_db()
        other_row.refresh_from_db()
        self.assertEqual(target_row.validation_version, '8')
        self.assertEqual(target_row.correct_answer_fingerprint, 'frozen-target')
        self.assertEqual(other_row.correct_answer_fingerprint, 'frozen-other')


class CanaryPreflightCommandTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(username='plan16dr-preflight')
        deck = Deck.objects.create(
            user=user,
            title='Preflight',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.card = Card.objects.create(
            deck=deck,
            front_content='猫',
            front_reading='ねこ',
            back_content='cat',
        )

    def test_preflight_accepts_exact_manifest_without_writes_or_calls(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest = Path(temp_dir) / 'manifest.json'
            manifest.write_text(
                '{"k2h_card_ids": [%d], "h2k_card_ids": [%d]}'
                % (self.card.pk, self.card.pk),
                encoding='utf-8',
            )
            output = StringIO()
            simulated = {'report': {'eligible': 1, 'ai_required': 1}}
            with (
                patch(
                    'api.management.commands.preflight_vnext_canary.simulate_k2h_vnext',
                    return_value=simulated,
                ),
                patch(
                    'api.management.commands.preflight_vnext_canary.simulate_h2k_vnext',
                    return_value=simulated,
                ),
            ):
                call_command(
                    'preflight_vnext_canary',
                    manifest=manifest,
                    run_id='PLAN16D-test',
                    provider='xkiro',
                    ai_enabled=True,
                    expected_per_pipeline=1,
                    stdout=output,
                )
        report = __import__('json').loads(output.getvalue())
        self.assertEqual(report['status'], 'PREFLIGHT_PASS')
        self.assertEqual(report['provider_calls'], 0)
        self.assertFalse(report['write_mode'])

    def test_preflight_rejects_all_and_gemini(self):
        with self.assertRaises(CommandError):
            call_command(
                'preflight_vnext_canary',
                manifest='missing.json',
                run_id='PLAN16D-test',
                provider='xkiro',
                all_cards=True,
            )
        with self.assertRaises(CommandError):
            call_command(
                'preflight_vnext_canary',
                manifest='missing.json',
                run_id='PLAN16D-test',
                provider='gemini',
            )
