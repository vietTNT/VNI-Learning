from collections import Counter, defaultdict
import hashlib
import logging
import random
import re
import uuid

from django.conf import settings
from django.db import transaction
from django.db.models import Case, F, IntegerField, Q, When
from django.utils import timezone

from api.ai.ollama_provider import OllamaProvider
from api.ai.service import get_provider
from api.ai.xkiro_provider import XkiroProvider
from api.models import (
    Card,
    CardProgress,
    DistractorCache,
    LearnSession,
    LearnSessionCard,
    TestQuestion,
    TestResponse,
    TestSession,
)
from api.services.learn import meaning_alternatives, normalize_answer
from api.services.deck_visibility import public_deck_filter
from api.services.remote_provider_gate import record_ai_provider_call
from api.services.answer_matching import (
    AnswerSpec,
    build_answer_spec,
    fallback_answer_spec,
    match_answer,
)


FORBIDDEN_DISTRACTOR_TEXT = re.compile(
    r'(^|\s)(đáp án sai|có thể là|incorrect answer|maybe|[A-H][.):])',
    re.IGNORECASE,
)

logger = logging.getLogger(__name__)


def _fingerprint(value):
    return hashlib.sha256(normalize_answer(value).encode('utf-8')).hexdigest()


def _question_sides(card, direction):
    if direction == LearnSession.Direction.BACK_TO_FRONT:
        return card.back_content, card.front_content
    return card.front_content, card.back_content


def _target_language(card, direction):
    if direction == LearnSession.Direction.BACK_TO_FRONT:
        return card.deck.front_lang
    return card.deck.back_lang


def _matches_language(text, language):
    selected = str(language or '').casefold()
    if selected == 'japanese':
        return bool(re.search(r'[\u3040-\u30ff\u3400-\u9fff]', text))
    if selected == 'korean':
        return bool(re.search(r'[\uac00-\ud7af]', text))
    if selected in {'chinese', 'mandarin'}:
        return bool(re.search(r'[\u3400-\u9fff]', text))
    return True


def _valid_distractor(text, *, correct_answer, existing, language=''):
    candidate = str(text or '').strip()
    normalized = normalize_answer(candidate)
    if not normalized or len(candidate) > 300 or normalized in existing:
        return False
    if '<' in candidate or '```' in candidate or candidate.startswith(('{', '[')):
        return False
    if FORBIDDEN_DISTRACTOR_TEXT.search(candidate):
        return False
    if not _matches_language(candidate, language):
        return False
    if meaning_alternatives(candidate) & meaning_alternatives(correct_answer):
        return False
    return True


def generate_ollama_distractors(
    *, prompt, correct_answer, language, direction, difficulty, count,
):
    provider = OllamaProvider(model_tier='fast')
    return generate_provider_distractors(
        provider=provider,
        prompt=prompt,
        correct_answer=correct_answer,
        language=language,
        direction=direction,
        difficulty=difficulty,
        count=count,
    )


def generate_provider_distractors(
    *, provider, prompt, correct_answer, language, direction, difficulty, count,
):
    record_ai_provider_call(
        f'{type(provider).__module__}.{type(provider).__name__}.generate_distractors'
    )
    items = provider.generate_distractors(
        prompt=prompt,
        correct_answer=correct_answer,
        language=language,
        direction=direction,
        difficulty=difficulty,
        count=count,
    )
    return [
        item['text']
        for item in items
        if item.get('text') and float(item.get('confidence', 0)) >= 0.5
    ]


def _candidate_cards(user, card, direction, candidate_pool=None):
    target_language = _target_language(card, direction)
    language_field = 'deck__front_lang' if direction == LearnSession.Direction.BACK_TO_FRONT else 'deck__back_lang'
    if candidate_pool is None:
        allowed = Q(deck__user=user)
        if getattr(settings, 'DISTRACTOR_ALLOW_PUBLIC_POOL', True):
            allowed |= public_deck_filter('deck__')
        candidates = Card.objects.select_related('deck').filter(allowed).exclude(pk=card.pk)
        if target_language:
            candidates = candidates.filter(**{language_field: target_language})
        rows = list(candidates)
    else:
        deck_language_field = 'front_lang' if direction == LearnSession.Direction.BACK_TO_FRONT else 'back_lang'
        rows = [
            candidate for candidate in candidate_pool
            if candidate.pk != card.pk
            and (not target_language or getattr(candidate.deck, deck_language_field) == target_language)
        ]
    return sorted(
        rows,
        key=lambda candidate: (
            0 if candidate.deck_id == card.deck_id else 1 if candidate.deck.user_id == user.pk else 2,
            candidate.pk,
        ),
    )


def _cache_key(card, direction, correct_answer, difficulty):
    return card.pk, direction, _fingerprint(correct_answer), difficulty


def _cache_candidate_limit():
    return max(1, int(getattr(settings, 'DISTRACTOR_CACHE_MAX_CANDIDATES', 12)))


def _candidate_pool_limit():
    return max(1, int(getattr(settings, 'DISTRACTOR_CANDIDATE_POOL_LIMIT', 300)))


def _prefetch_distractor_cache(question_plans, difficulty):
    """Load usable cache rows once for the selected test questions."""
    if not getattr(settings, 'DISTRACTOR_CACHE_ENABLED', True):
        return {}

    keys = {
        _cache_key(plan['card'], plan['direction'], plan['correct_answer'], difficulty)
        for plan in question_plans
        if plan['distractor_count']
    }
    if not keys:
        return {}

    card_ids = {key[0] for key in keys}
    directions = {key[1] for key in keys}
    fingerprints = {key[2] for key in keys}
    rows_by_key = defaultdict(list)
    for row in DistractorCache.objects.filter(
        card_id__in=card_ids,
        direction__in=directions,
        correct_answer_fingerprint__in=fingerprints,
        difficulty=difficulty,
        validation_status=DistractorCache.ValidationStatus.VALID,
    ).order_by('card_id', 'direction', 'correct_answer_fingerprint', '-usage_count', 'id'):
        key = (row.card_id, row.direction, row.correct_answer_fingerprint, row.difficulty)
        if key in keys and len(rows_by_key[key]) < _cache_candidate_limit():
            rows_by_key[key].append(row)
    return dict(rows_by_key)


def _cached_distractor_count(*, card, direction, correct_answer, rows):
    """Count cache rows that still pass the same validation as generated text."""
    existing = {normalize_answer(correct_answer)}
    target_language = _target_language(card, direction)
    valid_count = 0
    for row in rows:
        if not _valid_distractor(
            row.distractor_text,
            correct_answer=correct_answer,
            existing=existing,
            language=target_language,
        ):
            continue
        existing.add(normalize_answer(row.distractor_text))
        valid_count += 1
    return valid_count


def _candidate_pool_for_test(user, question_plans):
    """Fetch a bounded, deterministic pool only when cache cannot fill a test."""
    allowed = Q(deck__user=user)
    if getattr(settings, 'DISTRACTOR_ALLOW_PUBLIC_POOL', True):
        allowed |= public_deck_filter('deck__')

    language_filters = Q()
    restrict_languages = True
    seen_languages = set()
    for plan in question_plans:
        target_language = _target_language(plan['card'], plan['direction'])
        if not target_language:
            restrict_languages = False
            break
        field = (
            'deck__front_lang'
            if plan['direction'] == LearnSession.Direction.BACK_TO_FRONT
            else 'deck__back_lang'
        )
        key = (field, target_language)
        if key not in seen_languages:
            language_filters |= Q(**{field: target_language})
            seen_languages.add(key)

    candidates = Card.objects.select_related('deck').filter(allowed)
    if restrict_languages and seen_languages:
        candidates = candidates.filter(language_filters)
    return list(
        candidates.only(
            'id', 'deck_id', 'front_content', 'back_content', 'front_reading',
            'deck__id', 'deck__user_id', 'deck__front_lang', 'deck__back_lang',
        ).order_by('deck_id', 'id')[:_candidate_pool_limit()]
    )


def _flush_cache_usage(cache_usage):
    if not cache_usage:
        return
    updates = [
        When(pk=cache_id, then=F('usage_count') + increment)
        for cache_id, increment in cache_usage.items()
    ]
    DistractorCache.objects.filter(pk__in=cache_usage).update(
        usage_count=Case(
            *updates,
            default=F('usage_count'),
            output_field=IntegerField(),
        ),
        updated_at=timezone.now(),
    )


def _enqueue_missing_distractors(card):
    """Schedule enrichment without making test creation wait for AI."""
    def enqueue():
        try:
            # This import is intentionally lazy: the worker imports helpers from this module.
            from api.services.distractor_generation import enqueue_card_distractor_generation

            enqueue_card_distractor_generation(card)
        except Exception:
            logger.exception('test_mode_distractor_enqueue_failed', extra={'card_id': card.pk})

    transaction.on_commit(enqueue)


def build_distractors(
    *, user, card, direction, correct_answer, count, difficulty, rng=None,
    candidate_pool=None, cached_rows=None, cache_usage=None, allow_remote=False,
):
    rng = rng or random.SystemRandom()
    existing = {normalize_answer(correct_answer)}
    distractors = []
    target_language = _target_language(card, direction)
    fingerprint = _fingerprint(correct_answer)
    shared_cache_usage = cache_usage if cache_usage is not None else Counter()
    flush_cache_usage = cache_usage is None

    try:
        if getattr(settings, 'DISTRACTOR_CACHE_ENABLED', True):
            if cached_rows is None:
                cached_rows = list(
                    DistractorCache.objects.filter(
                        card=card,
                        direction=direction,
                        correct_answer_fingerprint=fingerprint,
                        difficulty=difficulty,
                        validation_status=DistractorCache.ValidationStatus.VALID,
                    ).order_by('-usage_count', 'id')[:_cache_candidate_limit()]
                )
            for row in cached_rows:
                if not _valid_distractor(
                    row.distractor_text,
                    correct_answer=correct_answer,
                    existing=existing,
                    language=target_language,
                ):
                    continue
                distractors.append(row.distractor_text)
                existing.add(normalize_answer(row.distractor_text))
                shared_cache_usage[row.pk] += 1
                if len(distractors) == count:
                    return distractors

        candidates = _candidate_cards(user, card, direction, candidate_pool=candidate_pool)
        grouped = {}
        for candidate in candidates:
            rank = 0 if candidate.deck_id == card.deck_id else 1 if candidate.deck.user_id == user.pk else 2
            grouped.setdefault(rank, []).append(candidate)
        for rank in sorted(grouped):
            group = grouped[rank]
            rng.shuffle(group)
            if difficulty in {TestSession.Difficulty.HARD, TestSession.Difficulty.VERY_HARD}:
                group.sort(
                    key=lambda candidate: abs(
                        len(_question_sides(candidate, direction)[1]) - len(correct_answer)
                    )
                )
            for candidate in group:
                _, answer = _question_sides(candidate, direction)
                if not _valid_distractor(
                    answer,
                    correct_answer=correct_answer,
                    existing=existing,
                    language=target_language,
                ):
                    continue
                distractors.append(answer.strip())
                existing.add(normalize_answer(answer))
                if len(distractors) == count:
                    return distractors

        if not allow_remote:
            _enqueue_missing_distractors(card)
            return distractors

        selected_source = getattr(settings, 'DISTRACTOR_SOURCE', 'hybrid')
        providers = []
        if selected_source in {'hybrid', 'ollama'}:
            providers.append((
                DistractorCache.Source.OLLAMA,
                None,
                getattr(settings, 'DISTRACTOR_MODEL', ''),
            ))
        if selected_source in {'xkiro'} and getattr(settings, 'XKIRO_API_KEY', ''):
            providers.append((
                DistractorCache.Source.XKIRO,
                XkiroProvider(model_name=getattr(settings, 'XKIRO_DISTRACTOR_MODEL', '')),
                getattr(settings, 'XKIRO_DISTRACTOR_MODEL', ''),
            ))
        if selected_source in {'failover', 'multi', 'auto'}:
            providers.append((
                DistractorCache.Source.FAILOVER,
                get_provider('failover', task='distractor'),
                ','.join(getattr(settings, 'AI_DISTRACTOR_PROVIDER_ORDER', [])),
            ))

        prompt, _ = _question_sides(card, direction)
        for provider_source, provider, model_name in providers:
            missing = count - len(distractors)
            if missing <= 0:
                break
            try:
                if provider_source == DistractorCache.Source.OLLAMA:
                    generated = generate_ollama_distractors(
                        prompt=prompt,
                        correct_answer=correct_answer,
                        language=target_language,
                        direction=direction,
                        difficulty=difficulty,
                        count=missing,
                    )
                else:
                    generated = generate_provider_distractors(
                        provider=provider,
                        prompt=prompt,
                        correct_answer=correct_answer,
                        language=target_language,
                        direction=direction,
                        difficulty=difficulty,
                        count=missing,
                    )
            except Exception:
                continue

            for raw in generated:
                text = raw.get('text', '') if isinstance(raw, dict) else raw
                if not _valid_distractor(
                    text, correct_answer=correct_answer, existing=existing, language=target_language
                ):
                    continue
                cleaned = str(text).strip()
                distractors.append(cleaned)
                normalized = normalize_answer(cleaned)
                existing.add(normalized)
                if getattr(settings, 'DISTRACTOR_CACHE_ENABLED', True):
                    DistractorCache.objects.get_or_create(
                        card=card,
                        direction=direction,
                        correct_answer_fingerprint=fingerprint,
                        normalized_text=normalized,
                        difficulty=difficulty,
                        defaults={
                            'distractor_text': cleaned,
                            'source': provider_source,
                            'model_name': model_name,
                        },
                    )
                if len(distractors) == count:
                    break
        return distractors
    finally:
        if flush_cache_usage:
            _flush_cache_usage(shared_cache_usage)


def _cards_for_options(user, deck, options):
    cards = deck.cards.select_related('deck').order_by('id')
    scope = options['scope']
    known_card_ids = CardProgress.objects.filter(
        user=user,
        card__deck=deck,
        status=CardProgress.Status.KNOWN,
    ).values('card_id')
    if scope == TestSession.Scope.KNOWN:
        cards = cards.filter(pk__in=known_card_ids)
    elif scope == TestSession.Scope.NOT_KNOWN:
        cards = cards.exclude(pk__in=known_card_ids)
    elif scope == TestSession.Scope.INCORRECT:
        source = options.get('source_session')
        if source is None:
            return []
        incorrect_ids = source.questions.filter(response__is_correct=False).values_list('card_id', flat=True)
        cards = cards.filter(pk__in=incorrect_ids)
    return list(cards.distinct())


def _configured_count(value, available):
    if value == 'all':
        return available, available
    return int(value), min(int(value), available)


def _choose_direction(configured, rng):
    if configured == LearnSession.Direction.MIXED:
        return rng.choice([LearnSession.Direction.FRONT_TO_BACK, LearnSession.Direction.BACK_TO_FRONT])
    return configured


def _choice_payload(correct_answer, distractors, *, option_count, shuffle, rng):
    possible_sizes = [size for size in (option_count, 6, 4, 2) if size <= option_count]
    possible_sizes = list(dict.fromkeys(possible_sizes))
    size = next((candidate for candidate in possible_sizes if len(distractors) >= candidate - 1), None)
    if size is None:
        return [], ''
    correct_id = str(uuid.uuid4())
    choices = [
        {'id': str(uuid.uuid4()), 'text': text}
        for text in distractors[:size - 1]
    ] + [{'id': correct_id, 'text': correct_answer}]
    if shuffle:
        rng.shuffle(choices)
    assert len(choices) == size
    assert len({normalize_answer(item['text']) for item in choices}) == size
    assert sum(item['id'] == correct_id for item in choices) == 1
    return choices, correct_id


@transaction.atomic
def create_test_session(*, user, deck, options, rng=None, cards_override=None, source_session=None):
    rng = rng or random.SystemRandom()
    options = dict(options)
    options['source_session'] = source_session or options.get('source_session')
    if cards_override is None:
        cards = _cards_for_options(user, deck, options)
    else:
        override_ids = [card.pk for card in cards_override]
        cards_by_id = {
            card.pk: card
            for card in Card.objects.select_related('deck').filter(pk__in=override_ids)
        }
        cards = [cards_by_id[card_id] for card_id in override_ids if card_id in cards_by_id]
    requested, actual = _configured_count(options['question_count'], len(cards))
    if actual == 0:
        return None
    selected = cards[:]
    if options['shuffle_questions']:
        rng.shuffle(selected)
    selected = selected[:actual]
    question_types = list(options['question_types'])

    question_plans = []
    for position, card in enumerate(selected):
        direction = _choose_direction(options['direction'], rng)
        prompt, correct_answer = _question_sides(card, direction)
        question_type = question_types[position % len(question_types)]
        expected = position % 2 == 0 if question_type == TestQuestion.QuestionType.TRUE_FALSE else None
        distractor_count = (
            options['option_count'] - 1
            if question_type == TestQuestion.QuestionType.MULTIPLE_CHOICE
            else 1
            if question_type == TestQuestion.QuestionType.TRUE_FALSE and not expected
            else 0
        )
        plan = {
            'position': position,
            'card': card,
            'direction': direction,
            'prompt': prompt,
            'correct_answer': correct_answer,
            'answer_spec': build_answer_spec(card, direction, question_type='written'),
            'question_type': question_type,
            'expected': expected,
            'distractor_count': distractor_count,
        }
        if distractor_count:
            plan['cache_key'] = _cache_key(
                card,
                direction,
                correct_answer,
                options['distractor_difficulty'],
            )
        question_plans.append(plan)

    cache_rows_by_key = _prefetch_distractor_cache(
        question_plans,
        options['distractor_difficulty'],
    )
    plans_needing_distractors = [plan for plan in question_plans if plan['distractor_count']]
    needs_candidate_pool = any(
        _cached_distractor_count(
            card=plan['card'],
            direction=plan['direction'],
            correct_answer=plan['correct_answer'],
            rows=cache_rows_by_key.get(plan['cache_key'], ()),
        ) < plan['distractor_count']
        for plan in plans_needing_distractors
    )
    candidate_pool = (
        _candidate_pool_for_test(user, plans_needing_distractors)
        if needs_candidate_pool
        else []
    )
    cache_usage = Counter()
    allow_remote = bool(getattr(settings, 'TEST_SESSION_SYNC_AI_DISTRACTORS', False))

    session = TestSession.objects.create(
        user=user,
        deck=deck,
        source_session=source_session,
        scope=options['scope'],
        direction=options['direction'],
        enabled_question_types=question_types,
        requested_question_count=requested,
        actual_question_count=actual,
        option_count=options['option_count'],
        distractor_difficulty=options['distractor_difficulty'],
        shuffle_questions=options['shuffle_questions'],
        shuffle_choices=options['shuffle_choices'],
    )

    questions = []
    for plan in question_plans:
        position = plan['position']
        card = plan['card']
        direction = plan['direction']
        prompt = plan['prompt']
        correct_answer = plan['correct_answer']
        answer_spec = plan['answer_spec']
        question_type = plan['question_type']
        choices = []
        correct_choice_id = ''
        presented = ''
        expected = plan['expected']
        if question_type == TestQuestion.QuestionType.MULTIPLE_CHOICE:
            distractors = build_distractors(
                user=user, card=card, direction=direction, correct_answer=correct_answer,
                count=options['option_count'] - 1,
                difficulty=options['distractor_difficulty'], rng=rng,
                candidate_pool=candidate_pool,
                cached_rows=cache_rows_by_key.get(plan['cache_key'], ()),
                cache_usage=cache_usage,
                allow_remote=allow_remote,
            )
            choices, correct_choice_id = _choice_payload(
                correct_answer, distractors, option_count=options['option_count'],
                shuffle=options['shuffle_choices'], rng=rng,
            )
            if not choices:
                question_type = TestQuestion.QuestionType.WRITTEN
        elif question_type == TestQuestion.QuestionType.TRUE_FALSE:
            if expected:
                presented = correct_answer
            else:
                distractors = build_distractors(
                    user=user, card=card, direction=direction, correct_answer=correct_answer,
                    count=1, difficulty=options['distractor_difficulty'], rng=rng,
                    candidate_pool=candidate_pool,
                    cached_rows=cache_rows_by_key.get(plan['cache_key'], ()),
                    cache_usage=cache_usage,
                    allow_remote=allow_remote,
                )
                if distractors:
                    presented = distractors[0]
                else:
                    question_type = TestQuestion.QuestionType.WRITTEN
                    expected = None
        questions.append(TestQuestion(
            session=session,
            card=card,
            position=position,
            question_type=question_type,
            direction=direction,
            prompt_snapshot=prompt,
            presented_answer_snapshot=presented,
            correct_answer_snapshot=correct_answer,
            accepted_answers_snapshot=answer_spec.to_snapshot(),
            choices=choices,
            correct_choice_id=correct_choice_id,
            expected_boolean=expected,
        ))
    TestQuestion.objects.bulk_create(questions)
    _flush_cache_usage(cache_usage)
    return session


@transaction.atomic
def save_test_response(*, session, question, data):
    session = TestSession.objects.select_for_update().get(pk=session.pk)
    if session.status != TestSession.Status.DRAFT:
        raise ValueError('Submitted tests cannot be changed.')
    response, _ = TestResponse.objects.get_or_create(question=question)
    if question.question_type == TestQuestion.QuestionType.MULTIPLE_CHOICE:
        choice_id = data.get('selected_choice_id', '')
        if choice_id and choice_id not in {choice['id'] for choice in question.choices}:
            raise TypeError('Select a valid choice.')
        response.selected_choice_id = choice_id
        response.submitted_text = ''
        response.selected_boolean = None
    elif question.question_type == TestQuestion.QuestionType.TRUE_FALSE:
        response.selected_boolean = data.get('selected_boolean')
        response.submitted_text = ''
        response.selected_choice_id = ''
    else:
        response.submitted_text = str(data.get('submitted_text', ''))
        response.selected_choice_id = ''
        response.selected_boolean = None
    response.is_correct = None
    response.awarded_points = 0
    response.save()
    session.updated_at = timezone.now()
    session.save(update_fields=['updated_at'])
    return response


def _response_is_answered(question, response):
    if response is None:
        return False
    if question.question_type == TestQuestion.QuestionType.MULTIPLE_CHOICE:
        return bool(response.selected_choice_id)
    if question.question_type == TestQuestion.QuestionType.TRUE_FALSE:
        return response.selected_boolean is not None
    return bool(response.submitted_text.strip())


@transaction.atomic
def submit_test_session(session):
    locked = TestSession.objects.select_for_update().get(pk=session.pk)
    if locked.status == TestSession.Status.SUBMITTED:
        return locked
    questions = list(locked.questions.select_related('response').all())
    correct = incorrect = unanswered = 0
    for question in questions:
        try:
            response = question.response
        except TestResponse.DoesNotExist:
            response = None
        if not _response_is_answered(question, response):
            unanswered += 1
            continue
        if question.question_type == TestQuestion.QuestionType.MULTIPLE_CHOICE:
            is_correct = response.selected_choice_id == question.correct_choice_id
        elif question.question_type == TestQuestion.QuestionType.TRUE_FALSE:
            is_correct = response.selected_boolean == question.expected_boolean
        else:
            try:
                spec = AnswerSpec.from_snapshot(question.accepted_answers_snapshot)
            except (TypeError, ValueError):
                spec = fallback_answer_spec(
                    canonical_answer=question.correct_answer_snapshot,
                    question_direction=question.direction,
                    question_type=question.question_type,
                )
            is_correct = match_answer(response.submitted_text, spec).is_correct
        response.is_correct = is_correct
        response.awarded_points = question.points if is_correct else 0
        response.save(update_fields=['is_correct', 'awarded_points', 'answered_at'])
        if is_correct:
            correct += 1
        else:
            incorrect += 1
    total = len(questions)
    locked.correct_count = correct
    locked.incorrect_count = incorrect
    locked.unanswered_count = unanswered
    locked.score = (correct / total * 100) if total else 0
    locked.status = TestSession.Status.SUBMITTED
    locked.submitted_at = timezone.now()
    locked.save()
    return locked


def retry_incorrect_session(session, *, rng=None):
    incorrect_cards = [
        question.card
        for question in session.questions.select_related('card', 'response')
        if question.card_id and hasattr(question, 'response') and question.response.is_correct is False
    ]
    if not incorrect_cards:
        return None
    options = {
        'scope': TestSession.Scope.INCORRECT,
        'question_count': len(incorrect_cards),
        'question_types': session.enabled_question_types,
        'direction': session.direction,
        'option_count': session.option_count,
        'distractor_difficulty': session.distractor_difficulty,
        'shuffle_questions': session.shuffle_questions,
        'shuffle_choices': session.shuffle_choices,
    }
    return create_test_session(
        user=session.user,
        deck=session.deck,
        options=options,
        rng=rng,
        cards_override=incorrect_cards,
        source_session=session,
    )


@transaction.atomic
def create_learn_from_incorrect(session):
    cards = [
        question.card
        for question in session.questions.select_related('card', 'response')
        if question.card_id and hasattr(question, 'response') and question.response.is_correct is False
    ]
    if not cards:
        return None
    learn = LearnSession.objects.create(
        user=session.user,
        deck=session.deck,
        scope=LearnSession.Scope.ALL,
        direction=session.direction,
        enabled_question_types=['multiple_choice', 'reading', 'written'],
        total_cards=len(cards),
    )
    LearnSessionCard.objects.bulk_create(
        LearnSessionCard(session=learn, card=card, queue_position=index)
        for index, card in enumerate(cards)
    )
    return learn
