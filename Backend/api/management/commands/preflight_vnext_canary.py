import json
import hashlib
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from api.models import Card
from api.services.lexicon import is_kanji_reading_eligible
from api.services.vnext_execution import (
    AIProviderBudget,
    CanaryExecutionContext,
    HIRAGANA_TO_KANJI,
    KANJI_TO_HIRAGANA,
    MAX_AI_ATTEMPTS_PER_CARD,
    MAX_PLAN16D_AI_CALLS,
    VNEXT_CANARY_VERSIONS,
)
from api.services.vnext_simulation import simulate_h2k_vnext, simulate_k2h_vnext


SUPPORTED_PROVIDERS = frozenset({'xkiro', 'nvidia', 'huggingface'})


class Command(BaseCommand):
    help = 'Read-only, exact-manifest VNext canary preflight; never writes pools or calls AI.'

    def add_arguments(self, parser):
        parser.add_argument('--manifest', type=Path, required=True)
        parser.add_argument('--run-id', required=True)
        parser.add_argument('--provider', required=True)
        parser.add_argument('--ai-enabled', action='store_true')
        parser.add_argument('--max-ai-attempts', type=int, default=2)
        parser.add_argument('--max-ai-calls', type=int, default=24)
        parser.add_argument('--expected-per-pipeline', type=int, default=15)
        parser.add_argument('--all', action='store_true', dest='all_cards')

    def handle(self, *args, **options):
        if options['all_cards']:
            raise CommandError('--all is forbidden in scoped VNext canary mode.')
        provider = str(options['provider']).strip().casefold()
        if provider == 'gemini':
            raise CommandError('Gemini is forbidden for VNext canaries.')
        if provider not in SUPPORTED_PROVIDERS:
            raise CommandError('Provider is not in the explicit VNext canary allowlist.')
        if not 0 <= options['max_ai_attempts'] <= MAX_AI_ATTEMPTS_PER_CARD:
            raise CommandError('--max-ai-attempts must be between 0 and 2.')
        if not 0 <= options['max_ai_calls'] <= MAX_PLAN16D_AI_CALLS:
            raise CommandError('--max-ai-calls must be between 0 and 24.')

        if options['expected_per_pipeline'] < 1:
            raise CommandError('--expected-per-pipeline must be positive.')
        manifest, manifest_hash = self._load_manifest(options['manifest'])
        k2h_ids = self._exact_ids(manifest, 'k2h_card_ids')
        h2k_ids = self._exact_ids(manifest, 'h2k_card_ids')
        if (
            len(k2h_ids) != options['expected_per_pipeline']
            or len(h2k_ids) != options['expected_per_pipeline']
        ):
            raise CommandError('Manifest has the wrong exact per-pipeline Card count.')
        all_ids = k2h_ids | h2k_ids
        cards = {
            card.pk: card
            for card in Card.objects.select_related('deck').filter(pk__in=all_ids)
        }
        missing = sorted(all_ids - cards.keys())
        ineligible = sorted(
            card_id for card_id, card in cards.items()
            if not is_kanji_reading_eligible(card)
        )
        if missing or ineligible:
            raise CommandError(
                f'Manifest rejected; missing={missing}; ineligible={ineligible}'
            )

        context = CanaryExecutionContext.canary(
            run_id=options['run_id'],
            allowed_targets={
                *((card_id, KANJI_TO_HIRAGANA) for card_id in k2h_ids),
                *((card_id, HIRAGANA_TO_KANJI) for card_id in h2k_ids),
            },
            version_overrides=VNEXT_CANARY_VERSIONS,
            ai_enabled=options['ai_enabled'],
            max_ai_attempts_per_card=options['max_ai_attempts'],
            ai_budget=AIProviderBudget(max_calls=options['max_ai_calls']),
            provider_allowlist={provider},
            dry_run=True,
        )
        k2h = simulate_k2h_vnext(card_ids=sorted(k2h_ids))
        h2k = simulate_h2k_vnext(card_ids=sorted(h2k_ids))
        report = {
            'status': 'PREFLIGHT_PASS',
            'write_mode': False,
            'provider_calls': 0,
            'manifest': {
                'sha256': manifest_hash,
                'k2h_count': len(k2h_ids),
                'h2k_count': len(h2k_ids),
                'total_targets': len(k2h_ids) + len(h2k_ids),
            },
            'policy': context.audit_snapshot(),
            'ai_eligible': {
                KANJI_TO_HIRAGANA: k2h['report'].get('ai_required', 0),
                HIRAGANA_TO_KANJI: h2k['report'].get('ai_required', 0),
            },
            'non_allowlisted_denied': True,
            'all_selector_denied': True,
            'gemini_denied': True,
            'local_generation': {
                KANJI_TO_HIRAGANA: k2h['report'],
                HIRAGANA_TO_KANJI: h2k['report'],
            },
        }
        self.stdout.write(json.dumps(report, ensure_ascii=True, sort_keys=True))

    @staticmethod
    def _load_manifest(path):
        try:
            raw = path.read_bytes()
            payload = json.loads(raw.decode('utf-8'))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise CommandError('Manifest is unreadable or invalid JSON.') from exc
        if not isinstance(payload, dict):
            raise CommandError('Manifest root must be an object.')
        return payload, hashlib.sha256(raw).hexdigest()

    @staticmethod
    def _exact_ids(manifest, key):
        values = manifest.get(key)
        if not isinstance(values, list) or any(
            isinstance(value, bool) or not isinstance(value, int) or value <= 0
            for value in values
        ):
            raise CommandError(f'{key} must be a list of positive integer Card IDs.')
        if len(values) != len(set(values)):
            raise CommandError(f'{key} contains duplicate Card IDs.')
        return frozenset(values)
