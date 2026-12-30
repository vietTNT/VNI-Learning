import logging

from api.models import (
    HiraganaKanjiDistractorCandidate,
    HiraganaKanjiDistractorSet,
)
from api.services.hiragana_kanji_distractors import (
    get_prepared_choices as get_prepared_hiragana_kanji_choices,
    precompute_card as precompute_hiragana_kanji_card,
    prompt_fingerprint as hiragana_kanji_prompt_fingerprint,
)
from api.services.lexicon import active_jmdict_snapshot, is_kanji_reading_eligible
from api.services.reading_distractors import (
    PRONUNCIATION_VARIANT_AMBIGUOUS,
    READING_DISTRACTOR_COUNT,
    get_prepared_reading_choices,
    precompute_card as precompute_reading_card,
    resolve_card_reading_target,
)
from api.services.vnext_execution import (
    HIRAGANA_TO_KANJI,
    KANJI_TO_HIRAGANA,
    ranker_version_for,
    resolve_required_version,
    validation_version_for,
)


logger = logging.getLogger(__name__)


def resolve_reading_choices(
    card,
    *,
    required_count=READING_DISTRACTOR_COUNT,
    allow_ai=None,
    execution_context=None,
):
    """Resolve Kanji -> Hiragana only from the validated persisted pool.

    ``allow_ai`` remains accepted for backwards-compatible callers, but is
    deliberately ignored: no runtime AI value may turn a typed-reading fallback
    into a multiple-choice question.
    """
    del allow_ai
    if required_count != READING_DISTRACTOR_COUNT or not is_kanji_reading_eligible(card):
        return []

    required_version = resolve_required_version(
        card,
        KANJI_TO_HIRAGANA,
        execution_context,
    )
    choices = get_prepared_reading_choices(
        card,
        increment_usage=False,
        validation_version=required_version,
    )
    if len(choices) == required_count:
        return choices

    resolution = resolve_card_reading_target(
        card,
        validation_version=required_version,
    )
    if resolution.ambiguity_mode == PRONUNCIATION_VARIANT_AMBIGUOUS:
        # A weak multi-reading target may use an already-audited pool, but a
        # user request must not synchronously promote it to MCQ. The worker
        # prepares and validates that pool out of band; typing is safe until then.
        return []

    try:
        precompute_reading_card(
            card,
            force=True,
            validation_version=required_version,
            execution_context=execution_context,
        )
    except Exception as exc:  # A repair failure must not break Learn.
        logger.info(
            'reading_database_precompute_unavailable',
            extra={'card_id': card.pk, 'error': type(exc).__name__},
        )
    choices = get_prepared_reading_choices(
        card,
        increment_usage=False,
        validation_version=required_version,
    )
    return choices if len(choices) == required_count else []


def _reverse_pool_ready(card, *, execution_context=None):
    snapshot = active_jmdict_snapshot()
    if snapshot is None:
        return False
    algorithm_version = resolve_required_version(
        card,
        HIRAGANA_TO_KANJI,
        execution_context,
    )
    validation_version = validation_version_for(
        HIRAGANA_TO_KANJI,
        algorithm_version,
    )
    ranker_version = ranker_version_for(
        HIRAGANA_TO_KANJI,
        algorithm_version,
    )
    prepared = HiraganaKanjiDistractorSet.objects.filter(
        card=card,
        status=HiraganaKanjiDistractorSet.Status.COMPLETED,
        validation_version=validation_version,
        source_dictionary_version=snapshot.source_version,
        prompt_fingerprint=hiragana_kanji_prompt_fingerprint(
            card,
            snapshot,
            validation_version=validation_version,
            ranker_version=ranker_version,
        ),
    ).first()
    if prepared is None:
        return False
    distinct_lexeme_count = HiraganaKanjiDistractorCandidate.objects.filter(
        distractor_set=prepared,
        validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
        validation_version=validation_version,
        lexicon_written_form__isnull=False,
    ).values('lexicon_written_form__entry_id').distinct().count()
    return distinct_lexeme_count >= 3


def repair_hiragana_kanji_pool(
    card,
    *,
    allow_ai=None,
    execution_context=None,
):
    """Repair the reverse pool locally from the active JMdict snapshot only."""
    del allow_ai
    if not is_kanji_reading_eligible(card):
        return False
    if _reverse_pool_ready(card, execution_context=execution_context):
        return True
    algorithm_version = resolve_required_version(
        card,
        HIRAGANA_TO_KANJI,
        execution_context,
    )
    try:
        precompute_hiragana_kanji_card(
            card,
            force=True,
            validation_version=validation_version_for(
                HIRAGANA_TO_KANJI,
                algorithm_version,
            ),
            ranker_version=ranker_version_for(
                HIRAGANA_TO_KANJI,
                algorithm_version,
            ),
            execution_context=execution_context,
        )
    except Exception as exc:
        logger.info(
            'kanji_database_precompute_unavailable',
            extra={'card_id': card.pk, 'error': type(exc).__name__},
        )
    return _reverse_pool_ready(card, execution_context=execution_context)


def resolve_reading_to_kanji_choices(
    session,
    card,
    *,
    rng=None,
    allow_ai=None,
    execution_context=None,
):
    """Resolve Hiragana -> Kanji from a locally validated pool or fall back."""
    if not is_kanji_reading_eligible(card):
        return None
    algorithm_version = resolve_required_version(
        card,
        HIRAGANA_TO_KANJI,
        execution_context,
    )
    validation_version = validation_version_for(
        HIRAGANA_TO_KANJI,
        algorithm_version,
    )
    ranker_version = ranker_version_for(
        HIRAGANA_TO_KANJI,
        algorithm_version,
    )
    snapshot = get_prepared_hiragana_kanji_choices(
        session,
        card,
        rng=rng,
        validation_version=validation_version,
        ranker_version=ranker_version,
    )
    if snapshot is not None and len(snapshot.get('choices', [])) == 4:
        return snapshot
    if not repair_hiragana_kanji_pool(
        card,
        allow_ai=allow_ai,
        execution_context=execution_context,
    ):
        return None
    snapshot = get_prepared_hiragana_kanji_choices(
        session,
        card,
        rng=rng,
        validation_version=validation_version,
        ranker_version=ranker_version,
    )
    return snapshot if snapshot is not None and len(snapshot.get('choices', [])) == 4 else None
