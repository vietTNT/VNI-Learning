import random
import re
import unicodedata

from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.utils import timezone

from api.models import (
    Card,
    CardProgress,
    LearnQuestion,
    LearnSession,
    LearnSessionCard,
    KanjiDistractorReview,
)
from api.services.answer_matching import (
    build_answer_spec,
    extract_meaning_variants,
    fallback_answer_spec,
    match_answer,
)
from api.services.lexicon import (
    contains_kanji,
    contains_katakana,
    is_kanji_reading_eligible,
)
from api.services.reading_distractors import (
    READING_VALIDATION_VERSION,
    normalize_reading_key,
    record_reading_choice_usage,
    resolve_card_reading_target,
    validate_reading_distractor,
)
from api.services.hiragana_kanji_distractors import (
    record_choice_selection,
    validate_prepared_choice_snapshot,
)
from api.services.hiragana_rules import is_valid_hiragana_reading
from api.services.learn_choice_ids import resolve_legacy_public_choice
from api.services.distractor_resolver import (
    resolve_reading_choices,
    resolve_reading_to_kanji_choices,
)
from api.services.vnext_execution import (
    HIRAGANA_TO_KANJI,
    KANJI_TO_HIRAGANA,
    ranker_version_for,
    resolve_required_version,
    validation_version_for,
)


class QuestionAlreadyAnswered(Exception):
    pass


KANJI_READING_QUESTION_TYPES = frozenset({
    LearnQuestion.QuestionType.READING,
    LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
    LearnQuestion.QuestionType.READING_TO_KANJI,
})


def _only_kanji_reading_types(question_types):
    enabled = set(question_types or [])
    return bool(enabled) and enabled.issubset(KANJI_READING_QUESTION_TYPES)


def require_cloze_access(user, question_types):
    from rest_framework.exceptions import PermissionDenied

    if 'cloze' in question_types and not (user.is_staff or user.is_superuser):
        raise PermissionDenied('Chỉ tài khoản admin được học điền từ vào chỗ trống.')


def normalize_answer(value):
    normalized = unicodedata.normalize('NFKC', str(value or ''))
    return re.sub(r'\s+', ' ', normalized.strip()).casefold()


def meaning_alternatives(value):
    variants = {normalize_answer(item) for item in extract_meaning_variants(value)}
    variants.add(normalize_answer(value))
    variants.discard('')
    return variants


def answer_matches(question, submitted_answer):
    card = getattr(question, 'card', None)
    if card is not None:
        spec = build_answer_spec(card, question.direction, question.question_type)
    else:
        spec = fallback_answer_spec(
            canonical_answer=question.correct_answer_snapshot,
            question_direction=question.direction,
            question_type=question.question_type,
        )
    return match_answer(submitted_answer, spec).is_correct


def create_learn_session(*, user, deck, options, rng=None, decks=None):
    require_cloze_access(user, options['question_types'])
    rng = rng or random.SystemRandom()
    source_deck_ids = sorted({item.pk for item in decks}) if decks is not None else [deck.pk]
    cards = Card.objects.filter(deck_id__in=source_deck_ids).order_by('id')
    known_card_ids = CardProgress.objects.filter(
        user=user,
        card__deck_id__in=source_deck_ids,
        status=CardProgress.Status.KNOWN,
    ).values('card_id')
    if options['scope'] == LearnSession.Scope.KNOWN:
        cards = cards.filter(pk__in=known_card_ids)
    elif options['scope'] == LearnSession.Scope.NOT_KNOWN:
        cards = cards.exclude(pk__in=known_card_ids)
    if _only_kanji_reading_types(options['question_types']):
        selected_cards = [
            card for card in cards
            if is_kanji_reading_eligible(card)
        ]
    else:
        selected_cards = list(cards)
    cloze_rows = {}
    if 'cloze' in options['question_types']:
        from api.services.saved_exams import build_question_bank

        rows = build_question_bank(
            source_deck_ids, ['cloze'], None, rng=rng,
            eligible_card_ids={card.pk for card in selected_cards},
        )
        cloze_rows = {row['card_id']: row for row in rows}
        selected_cards = [card for card in selected_cards if card.pk in cloze_rows]
    rng.shuffle(selected_cards)
    if options['limit'] != 'all':
        selected_cards = selected_cards[:options['limit']]
    if not selected_cards:
        return None

    with transaction.atomic():
        session = LearnSession.objects.create(
            user=user,
            deck=deck,
            scope=options['scope'],
            direction=options['direction'],
            enabled_question_types=options['question_types'],
            source_deck_ids=source_deck_ids,
            total_cards=len(selected_cards),
        )
        LearnSessionCard.objects.bulk_create(
            LearnSessionCard(session=session, card=card, queue_position=position,
                             cloze_snapshot=cloze_rows.get(card.pk, {}))
            for position, card in enumerate(selected_cards)
        )
    return session


def create_relearn_session(session, *, rng=None):
    require_cloze_access(session.user, session.enabled_question_types)
    rng = rng or random.SystemRandom()
    cards = list(
        session.session_cards.exclude(state=LearnSessionCard.State.MASTERED)
        .select_related('card')
        .order_by('queue_position', 'id')
    )
    if not cards:
        return None
    rng.shuffle(cards)
    with transaction.atomic():
        repeated = LearnSession.objects.create(
            user=session.user,
            deck=session.deck,
            scope=session.scope,
            direction=session.direction,
            enabled_question_types=session.enabled_question_types,
            source_deck_ids=session.source_deck_ids,
            total_cards=len(cards),
        )
        LearnSessionCard.objects.bulk_create(
            LearnSessionCard(session=repeated, card=row.card, queue_position=index,
                             cloze_snapshot=row.cloze_snapshot)
            for index, row in enumerate(cards)
        )
    return repeated


def _question_sides(card, direction):
    if direction == LearnSession.Direction.BACK_TO_FRONT:
        return card.back_content, card.front_content
    return card.front_content, card.back_content


def _question_example(card, direction):
    if direction == LearnSession.Direction.BACK_TO_FRONT:
        return card.example_translation.strip()
    example = card.example_sentence.strip()
    if not example:
        return ''
    return re.sub(re.escape(card.front_content), '____', example, flags=re.IGNORECASE)


def _has_kanji_reading(card):
    """Kanji-reading exercises are not meaningful for kana-only vocabulary."""
    return is_kanji_reading_eligible(card)


def _reading_choice_distractors(session, card, *, rng):
    return resolve_reading_choices(card)


def validate_final_question_choices(
    question_type,
    *,
    card,
    correct_answer,
    choices,
    correct_choice_id='',
    accepted_choice_ids=(),
    choice_schema_version=1,
    valid_target_readings=None,
    issued_admin_snapshot=False,
):
    """Validate pool evidence or an explicit admin approval before issuing MCQ.

    issued_admin_snapshot is only for questions already persisted by this service.
    Their editorial decision remains valid even if a later approval changes.
    """
    if not isinstance(choices, list) or len(choices) != 4:
        return False
    if not all(isinstance(choice, dict) for choice in choices):
        return False

    if question_type == LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE:
        from api.services.kanji_review import approved_manual_values
        approved = [] if issued_admin_snapshot else approved_manual_values(card, 'kanji_to_hiragana')
        if issued_admin_snapshot or (approved and sorted(choice.get('text', '') for choice in choices) == sorted([card.front_reading, *approved])):
            ids = [choice.get('card_id') for choice in choices]
            texts = [normalize_reading_key(choice.get('text', '')) for choice in choices]
            return ((issued_admin_snapshot or correct_answer == card.front_reading)
                    and all(texts)
                    and all(isinstance(value, int) for value in ids) and len(set(ids)) == 4
                    and any(choice['card_id'] == card.pk and choice['text'] == correct_answer for choice in choices))
        if not is_valid_hiragana_reading(correct_answer):
            return False
        if (
            normalize_reading_key(correct_answer)
            != normalize_reading_key(card.front_reading)
        ):
            return False
        if valid_target_readings is None:
            resolution = resolve_card_reading_target(
                card,
                validation_version=resolve_required_version(
                    card,
                    KANJI_TO_HIRAGANA,
                ),
            )
            if resolution.error:
                return False
            valid_target_readings = resolution.valid_readings
        valid_target_keys = {
            normalize_reading_key(value)
            for value in (valid_target_readings or [])
            if normalize_reading_key(value)
        }
        correct_key = normalize_reading_key(card.front_reading)
        if correct_key not in valid_target_keys:
            return False
        choice_ids = [choice.get('card_id') for choice in choices]
        if (
            any(not isinstance(choice_id, int) for choice_id in choice_ids)
            or len(set(choice_ids)) != 4
        ):
            return False
        correct_choices = [
            choice for choice in choices if choice['card_id'] == card.pk
        ]
        if len(correct_choices) != 1:
            return False
        if (
            normalize_reading_key(correct_choices[0].get('text', ''))
            != normalize_reading_key(correct_answer)
        ):
            return False
        valid_target_choice_keys = [
            normalize_reading_key(choice.get('text', ''))
            for choice in choices
            if normalize_reading_key(choice.get('text', ''))
            in valid_target_keys
        ]
        if valid_target_choice_keys != [correct_key]:
            return False
        seen = {normalize_reading_key(correct_answer)}
        for choice in choices:
            if choice['card_id'] == card.pk:
                continue
            if validate_reading_distractor(
                choice.get('text', ''),
                correct_reading=correct_answer,
                seen=seen,
            ) is None:
                return False
            seen.add(normalize_reading_key(choice['text']))
        return True

    if question_type == LearnQuestion.QuestionType.READING_TO_KANJI:
        from api.services.kanji_review import approved_manual_values
        approved = [] if issued_admin_snapshot else approved_manual_values(card, 'hiragana_to_kanji')
        manual_approval = issued_admin_snapshot or bool(
            approved and sorted(choice.get('text', '') for choice in choices) == sorted([card.front_content, *approved])
        )
        if choice_schema_version < 2:
            return False
        normalized = [normalize_answer(choice.get('text', '')) for choice in choices]
        if not all(normalized) or (not manual_approval and len(set(normalized)) != 4):
            return False
        if normalize_answer(correct_answer) != normalize_answer(card.front_content):
            return False
        choice_ids = [choice.get('choice_id') for choice in choices]
        if not all(isinstance(choice_id, str) and choice_id for choice_id in choice_ids):
            return False
        if len(set(choice_ids)) != 4:
            return False
        if list(accepted_choice_ids or []) != [correct_choice_id]:
            return False
        correct_choices = [
            choice for choice in choices
            if choice.get('choice_id') == correct_choice_id
        ]
        if (
            len(correct_choices) != 1
            or normalize_answer(correct_choices[0].get('text', ''))
            != normalize_answer(correct_answer)
            or not contains_kanji(correct_choices[0].get('text', ''))
            or contains_katakana(correct_choices[0].get('text', ''))
        ):
            return False
        if manual_approval:
            return True
        for choice in choices:
            if choice.get('choice_id') == correct_choice_id:
                continue
            if (
                not isinstance(choice.get('_candidate_id'), int)
                or choice['_candidate_id'] <= 0
                or not contains_kanji(choice.get('text', ''))
                or contains_katakana(choice.get('text', ''))
            ):
                return False
        return True
    return False


def _reading_choice_snapshot_is_valid(question):
    return validate_final_question_choices(
        LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
        card=question.card,
        correct_answer=question.correct_answer_snapshot,
        choices=question.choices,
        valid_target_readings=(question.accepted_orthographies or None),
        issued_admin_snapshot=sum(
            choice.get('source') == 'admin_approved'
            for choice in (question.choices or []) if isinstance(choice, dict)
        ) == 3,
    )


def _reading_to_kanji_choices(session, card, *, rng):
    return resolve_reading_to_kanji_choices(session, card, rng=rng)


def _reading_to_kanji_snapshot_is_valid(question):
    if question.choice_schema_version >= 2:
        # An issued question is an immutable assessment snapshot. Evidence was
        # checked at creation time; a later pool/dictionary invalidation must
        # not delete it or change how its stored choice IDs are graded.
        return validate_final_question_choices(
            LearnQuestion.QuestionType.READING_TO_KANJI,
            card=question.card,
            correct_answer=question.correct_answer_snapshot,
            choices=question.choices,
            correct_choice_id=question.correct_choice_id,
            accepted_choice_ids=question.accepted_choice_ids,
            choice_schema_version=question.choice_schema_version,
            issued_admin_snapshot=sum(
                choice.get('source_type') == 'admin_approved'
                for choice in (question.choices or []) if isinstance(choice, dict)
            ) == 3,
        )
    # Legacy pending questions remain answerable by their original card IDs.
    choices = question.choices or []
    return sum(choice.get('card_id') == question.card_id for choice in choices) == 1


def build_question(session, *, rng=None):
    require_cloze_access(session.user, session.enabled_question_types)
    pending = session.questions.filter(status=LearnQuestion.Status.PENDING).order_by('-created_at', '-id').first()
    if pending is not None:
        stale_reading_fallback = False
        if (
            pending.question_type == LearnQuestion.QuestionType.WRITTEN
            and pending.ambiguity_mode == 'fallback_written_reading'
            and _has_kanji_reading(pending.card)
            and any(
                question_type in session.enabled_question_types
                for question_type in (
                    LearnQuestion.QuestionType.READING,
                    LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
                )
            )
        ):
            refreshed_target = resolve_card_reading_target(
                pending.card,
                validation_version=resolve_required_version(
                    pending.card,
                    KANJI_TO_HIRAGANA,
                ),
            )
            from api.services.kanji_review import approved_manual_values
            stale_reading_fallback = not refreshed_target.error or bool(
                approved_manual_values(pending.card, 'kanji_to_hiragana')
            )
        if (
            pending.question_type == LearnQuestion.QuestionType.WRITTEN
            and pending.ambiguity_mode == 'fallback_written_kanji'
            and LearnQuestion.QuestionType.READING_TO_KANJI in session.enabled_question_types
            and _has_kanji_reading(pending.card)
        ):
            from api.services.kanji_review import approved_manual_values
            stale_reading_fallback = bool(approved_manual_values(pending.card, 'hiragana_to_kanji'))
        reading_question_is_eligible = (
            pending.question_type not in KANJI_READING_QUESTION_TYPES
            or is_kanji_reading_eligible(pending.card)
        )
        snapshot_is_valid = (
            not stale_reading_fallback
            and reading_question_is_eligible
            and (
                _reading_choice_snapshot_is_valid(pending)
                if pending.question_type
                == LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE
                else _reading_to_kanji_snapshot_is_valid(pending)
                if pending.question_type
                == LearnQuestion.QuestionType.READING_TO_KANJI
                else True
            )
        )
        if snapshot_is_valid:
            return pending
        pending.delete()

    rng = rng or random.SystemRandom()
    review_rows = KanjiDistractorReview.objects.filter(card_id=OuterRef('card_id'))
    active_session_cards = (
        session.session_cards.select_related('card', 'card__deck')
        .annotate(
            _approved_k2h_candidates=Subquery(
                review_rows.filter(pipeline=KANJI_TO_HIRAGANA)
                .values('approved_candidates')[:1]
            ),
            _approved_k2h_version=Subquery(
                review_rows.filter(pipeline=KANJI_TO_HIRAGANA)
                .values('approved_version')[:1]
            ),
            _approved_h2k_candidates=Subquery(
                review_rows.filter(pipeline=HIRAGANA_TO_KANJI)
                .values('approved_candidates')[:1]
            ),
            _approved_h2k_version=Subquery(
                review_rows.filter(pipeline=HIRAGANA_TO_KANJI)
                .values('approved_version')[:1]
            ),
        )
        .exclude(state=LearnSessionCard.State.MASTERED)
        .order_by('queue_position', 'id')
    )
    if _only_kanji_reading_types(session.enabled_question_types):
        session_card = next(
            (
                row for row in active_session_cards
                if is_kanji_reading_eligible(row.card)
            ),
            None,
        )
    else:
        session_card = active_session_cards.first()
    if session_card is None:
        return None
    if 'cloze' in session.enabled_question_types:
        row = session_card.cloze_snapshot
        choices = [{'card_id': session_card.card_id, 'text': row['answer']}]
        choices.extend({'card_id': -(index + 1), 'text': text}
                       for index, text in enumerate(row['distractors']))
        rng.shuffle(choices)
        return LearnQuestion.objects.create(
            session=session, card=session_card.card,
            question_type=LearnQuestion.QuestionType.CLOZE,
            direction=LearnSession.Direction.BACK_TO_FRONT,
            prompt_snapshot=row['prompt'], correct_answer_snapshot=row['answer'],
            hint_snapshot=row['detail'], hint_available=True, hint_required=True,
            choices=choices,
        )
    session_card.card._approved_manual_overrides = {
        KANJI_TO_HIRAGANA: (
            session_card._approved_k2h_candidates or [],
            session_card._approved_k2h_version or '',
        ),
        HIRAGANA_TO_KANJI: (
            session_card._approved_h2k_candidates or [],
            session_card._approved_h2k_version or '',
        ),
    }

    direction = session.direction
    if direction == LearnSession.Direction.MIXED:
        direction = rng.choice([
            LearnSession.Direction.FRONT_TO_BACK,
            LearnSession.Direction.BACK_TO_FRONT,
        ])
    prompt, correct_answer = _question_sides(session_card.card, direction)

    enabled = session.enabled_question_types
    distractors = []
    if LearnQuestion.QuestionType.MULTIPLE_CHOICE in enabled:
        seen_answers = {normalize_answer(correct_answer)}
        candidate_cards = list(
            session.cards.exclude(pk=session_card.card_id).order_by('id')
        )
        rng.shuffle(candidate_cards)
        for candidate in candidate_cards:
            _, answer = _question_sides(candidate, direction)
            normalized = normalize_answer(answer)
            if not normalized or normalized in seen_answers:
                continue
            seen_answers.add(normalized)
            distractors.append({'card_id': candidate.pk, 'text': answer})
            if len(distractors) == 3:
                break

    can_use_choices = bool(distractors)
    kanji_reading_available = _has_kanji_reading(session_card.card)
    reading_target = (
        resolve_card_reading_target(
            session_card.card,
            validation_version=resolve_required_version(
                session_card.card,
                KANJI_TO_HIRAGANA,
            ),
        )
        if kanji_reading_available
        else None
    )
    from api.services.kanji_review import approved_manual_values
    pronunciation_target_is_safe = bool(
        (reading_target is not None and not reading_target.error)
        or approved_manual_values(session_card.card, 'kanji_to_hiragana')
    )
    reading_choice_distractors = (
        _reading_choice_distractors(session, session_card.card, rng=rng)
        if (
            LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE in enabled
            and kanji_reading_available
        )
        else []
    )
    reading_to_kanji_snapshot = (
        _reading_to_kanji_choices(session, session_card.card, rng=rng)
        if (
            LearnQuestion.QuestionType.READING_TO_KANJI in enabled
            and kanji_reading_available
        )
        else None
    )
    reading_to_kanji_due = (
        LearnQuestion.QuestionType.READING_TO_KANJI in enabled
        and reading_to_kanji_snapshot is not None
        and len(reading_to_kanji_snapshot['choices']) == 4
        and (
            session_card.last_question_type != LearnQuestion.QuestionType.READING_TO_KANJI
            or len(enabled) == 1
        )
        and (session_card.attempts > 0 or len(enabled) == 1)
    )
    reading_choice_due = (
        LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE in enabled
        and pronunciation_target_is_safe
        and len(reading_choice_distractors) == 3
        and (
            session_card.last_question_type != LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE
            or len(enabled) == 1
        )
        and (session_card.attempts > 0 or len(enabled) == 1)
    )
    reading_due = (
        LearnQuestion.QuestionType.READING in enabled
        and kanji_reading_available
        and pronunciation_target_is_safe
        and (
            session_card.last_question_type != LearnQuestion.QuestionType.READING
            or len(enabled) == 1
        )
        and (session_card.attempts > 0 or len(enabled) == 1)
    )
    if reading_to_kanji_due:
        question_type = LearnQuestion.QuestionType.READING_TO_KANJI
    elif reading_choice_due:
        question_type = LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE
    elif reading_due:
        question_type = LearnQuestion.QuestionType.READING
    elif (
        LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE in enabled
        and kanji_reading_available
        and len(reading_choice_distractors) < 3
    ):
        # A four-answer quiz is only valid with three distinct distractors.
        # Typing is safe only when the Card-specific pronunciation target is
        # unique or deterministically disambiguated. Ambiguous/source-invalid
        # targets fall through to the existing safe written-meaning mode.
        question_type = (
            LearnQuestion.QuestionType.READING
            if pronunciation_target_is_safe
            else LearnQuestion.QuestionType.WRITTEN
        )
    elif LearnQuestion.QuestionType.WRITTEN in enabled and session_card.attempts > 0:
        question_type = LearnQuestion.QuestionType.WRITTEN
    elif LearnQuestion.QuestionType.MULTIPLE_CHOICE in enabled and can_use_choices:
        question_type = LearnQuestion.QuestionType.MULTIPLE_CHOICE
    else:
        question_type = LearnQuestion.QuestionType.WRITTEN

    if question_type in {
        LearnQuestion.QuestionType.READING,
        LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
    }:
        direction = LearnSession.Direction.FRONT_TO_BACK
        prompt = session_card.card.front_content
        correct_answer = session_card.card.front_reading
    elif question_type == LearnQuestion.QuestionType.READING_TO_KANJI:
        direction = LearnSession.Direction.BACK_TO_FRONT
        prompt = session_card.card.front_reading
        correct_answer = session_card.card.front_content
    elif (
        question_type == LearnQuestion.QuestionType.WRITTEN
        and LearnQuestion.QuestionType.READING_TO_KANJI in enabled
        and len(enabled) == 1
        and kanji_reading_available
    ):
        # Safe fallback for an unavailable/ambiguous four-choice pool.
        direction = LearnSession.Direction.BACK_TO_FRONT
        prompt = session_card.card.front_reading
        correct_answer = session_card.card.front_content
    elif (
        question_type == LearnQuestion.QuestionType.WRITTEN
        and reading_target is not None
        and bool(reading_target.error)
        and any(
            item in enabled
            for item in (
                LearnQuestion.QuestionType.READING,
                LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
            )
        )
    ):
        # An unusable Card-specific pronunciation target becomes a normal
        # Kanji -> meaning question, independent of the session direction.
        direction = LearnSession.Direction.FRONT_TO_BACK
        prompt, correct_answer = _question_sides(session_card.card, direction)

    choices = []
    if question_type == LearnQuestion.QuestionType.MULTIPLE_CHOICE:
        choices = distractors + [{'card_id': session_card.card_id, 'text': correct_answer}]
        rng.shuffle(choices)
    elif question_type == LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE:
        choices = reading_choice_distractors + [{'card_id': session_card.card_id, 'text': correct_answer}]
        rng.shuffle(choices)
    elif question_type == LearnQuestion.QuestionType.READING_TO_KANJI:
        choices = reading_to_kanji_snapshot['choices']

    # This is deliberately the last gate before persistence.  The pool
    # resolvers may repair stale data, but they must never turn an invalid
    # snapshot into a question by filling it with unvalidated alternatives.
    if question_type == LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE:
        if not validate_final_question_choices(
            question_type,
            card=session_card.card,
            correct_answer=correct_answer,
            choices=choices,
            valid_target_readings=(
                reading_target.valid_readings if reading_target else None
            ),
        ):
            question_type = (
                LearnQuestion.QuestionType.READING
                if pronunciation_target_is_safe
                else LearnQuestion.QuestionType.WRITTEN
            )
            direction = LearnSession.Direction.FRONT_TO_BACK
            prompt, correct_answer = _question_sides(session_card.card, direction)
            if question_type == LearnQuestion.QuestionType.READING:
                prompt = session_card.card.front_content
                correct_answer = session_card.card.front_reading
            choices = []
    elif question_type == LearnQuestion.QuestionType.READING_TO_KANJI:
        if not (
            validate_final_question_choices(
                question_type,
                card=session_card.card,
                correct_answer=correct_answer,
                choices=choices,
                correct_choice_id=reading_to_kanji_snapshot.get('correct_choice_id', ''),
                accepted_choice_ids=reading_to_kanji_snapshot.get('accepted_choice_ids', []),
                choice_schema_version=reading_to_kanji_snapshot.get('choice_schema_version', 1),
            )
            and validate_prepared_choice_snapshot(
                session_card.card,
                reading_to_kanji_snapshot,
                validation_version=validation_version_for(
                    HIRAGANA_TO_KANJI,
                    resolve_required_version(
                        session_card.card,
                        HIRAGANA_TO_KANJI,
                    ),
                ),
                ranker_version=ranker_version_for(
                    HIRAGANA_TO_KANJI,
                    resolve_required_version(
                        session_card.card,
                        HIRAGANA_TO_KANJI,
                    ),
                ),
            )
        ):
            question_type = LearnQuestion.QuestionType.WRITTEN
            direction = LearnSession.Direction.BACK_TO_FRONT
            prompt = session_card.card.front_reading
            correct_answer = session_card.card.front_content
            choices = []
            reading_to_kanji_snapshot = None

    reading_to_kanji_metadata = (
        reading_to_kanji_snapshot
        if question_type == LearnQuestion.QuestionType.READING_TO_KANJI
        else {}
    )
    reading_metadata = (
        {
            'hint_snapshot': reading_target.hint,
            'hint_available': bool(reading_target.hint),
            'hint_required': reading_target.hint_required,
            'ambiguity_mode': reading_target.ambiguity_mode,
            'valid_target_readings': list(reading_target.valid_readings),
            'validation_version': resolve_required_version(
                session_card.card,
                KANJI_TO_HIRAGANA,
            ),
        }
        if (
            reading_target is not None
            and question_type in {
                LearnQuestion.QuestionType.READING,
                LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
            }
        )
        else {}
    )
    fallback_mode = (
        'fallback_written_kanji'
        if (
            question_type == LearnQuestion.QuestionType.WRITTEN
            and LearnQuestion.QuestionType.READING_TO_KANJI in enabled
            and len(enabled) == 1
            and kanji_reading_available
        )
        else 'fallback_written_reading'
        if (
            question_type == LearnQuestion.QuestionType.WRITTEN
            and reading_target is not None
            and bool(reading_target.error)
            and any(
                item in enabled
                for item in (
                    LearnQuestion.QuestionType.READING,
                    LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
                )
            )
        )
        else ''
    )

    question_metadata = reading_to_kanji_metadata or reading_metadata
    question = LearnQuestion.objects.create(
        session=session,
        card=session_card.card,
        question_type=question_type,
        direction=direction,
        prompt_snapshot=prompt,
        correct_answer_snapshot=correct_answer,
        example_snapshot=(
            reading_to_kanji_metadata.get('context_snapshot')
            or _question_example(session_card.card, direction)
        ),
        hint_snapshot=question_metadata.get('hint_snapshot', ''),
        hint_available=question_metadata.get('hint_available', False),
        hint_required=question_metadata.get('hint_required', False),
        choices=choices,
        correct_choice_id=reading_to_kanji_metadata.get('correct_choice_id', ''),
        accepted_choice_ids=reading_to_kanji_metadata.get('accepted_choice_ids', []),
        accepted_orthographies=(
            reading_to_kanji_metadata.get('accepted_orthographies', [])
            or reading_metadata.get('valid_target_readings', [])
        ),
        ambiguity_mode=question_metadata.get('ambiguity_mode', fallback_mode),
        target_lexeme_id=reading_to_kanji_metadata.get('target_lexeme_id'),
        target_sense_id=reading_to_kanji_metadata.get('target_sense_id'),
        validation_version=question_metadata.get('validation_version', ''),
        choice_schema_version=2 if reading_to_kanji_metadata else 1,
    )
    if question_type == LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE:
        record_reading_choice_usage(reading_choice_distractors)
    return question


def _rebuild_queue(session, current, *, retry_delay=None):
    active = list(
        LearnSessionCard.objects.select_for_update()
        .filter(session=session)
        .exclude(pk=current.pk)
        .exclude(state=LearnSessionCard.State.MASTERED)
        .order_by('queue_position', 'id')
    )
    mastered = list(
        LearnSessionCard.objects.select_for_update()
        .filter(session=session, state=LearnSessionCard.State.MASTERED)
        .exclude(pk=current.pk)
        .order_by('queue_position', 'id')
    )
    if current.state != LearnSessionCard.State.MASTERED:
        insertion = len(active) if retry_delay is None else min(retry_delay, len(active))
        active.insert(insertion, current)
    else:
        mastered.append(current)
    rows = active + mastered

    for index, row in enumerate(rows):
        row.queue_position = 1000000 + index
    LearnSessionCard.objects.bulk_update(rows, ['queue_position'])
    for index, row in enumerate(rows):
        row.queue_position = index
    LearnSessionCard.objects.bulk_update(rows, ['queue_position'])


def _sync_card_progress(user, card, *, is_mastered, answered_at):
    status = CardProgress.Status.KNOWN if is_mastered else CardProgress.Status.UNKNOWN
    progress, _ = CardProgress.objects.select_for_update().get_or_create(
        user=user,
        card=card,
        defaults={'status': status},
    )
    progress.status = status
    progress.last_reviewed_at = answered_at
    if is_mastered:
        progress.known_count += 1
    else:
        progress.unknown_count += 1
    progress.save()


def grade_question(
    *, session, question_id, selected_card_id=None, selected_choice_id=None,
    answer=None, skipped=False, rng=None
):
    require_cloze_access(session.user, session.enabled_question_types)
    with transaction.atomic():
        question = (
            LearnQuestion.objects.select_for_update()
            .filter(session=session, pk=question_id)
            .first()
        )
        if question is None:
            return None
        if question.status != LearnQuestion.Status.PENDING:
            raise QuestionAlreadyAnswered

        if skipped:
            submitted_answer = ''
            is_correct = False
        elif (
            question.question_type == LearnQuestion.QuestionType.READING_TO_KANJI
            and question.choice_schema_version >= 2
        ):
            choices_by_id = {
                choice.get('choice_id'): choice
                for choice in (question.choices or [])
                if choice.get('choice_id')
            }
            if selected_choice_id not in choices_by_id:
                raise ValueError('A valid selected_choice_id is required.')
            submitted_answer = choices_by_id[selected_choice_id]['text']
            is_correct = selected_choice_id in set(question.accepted_choice_ids or [])
            question.selected_choice_id = selected_choice_id
            record_choice_selection(
                question,
                selected_choice_id,
                is_correct=is_correct,
            )
        elif question.question_type in {
            LearnQuestion.QuestionType.CLOZE,
            LearnQuestion.QuestionType.MULTIPLE_CHOICE,
            LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
            LearnQuestion.QuestionType.READING_TO_KANJI,
        }:
            choice = resolve_legacy_public_choice(question, selected_choice_id)
            if choice is None:
                raise ValueError('A valid selected_choice_id is required.')
            submitted_answer = choice['text']
            is_correct = choice['card_id'] == question.card_id
            question.selected_choice_id = selected_choice_id
        else:
            if answer is None:
                raise ValueError('An answer is required.')
            submitted_answer = str(answer)
            is_correct = answer_matches(question, submitted_answer)

        answered_at = timezone.now()
        question.status = LearnQuestion.Status.ANSWERED
        question.submitted_answer = submitted_answer
        question.is_correct = is_correct
        question.answered_at = answered_at
        question.save(update_fields=[
            'status',
            'submitted_answer',
            'selected_choice_id',
            'is_correct',
            'answered_at',
        ])

        session_card = LearnSessionCard.objects.select_for_update().get(
            session=session,
            card=question.card,
        )
        session_card.attempts += 1
        session_card.last_question_type = question.question_type
        session_card.last_answered_at = answered_at
        if is_correct:
            session_card.correct_count += 1
            session_card.consecutive_correct += 1
            if question.question_type == LearnQuestion.QuestionType.WRITTEN:
                session_card.has_written_correct = True
            written_required = LearnQuestion.QuestionType.WRITTEN in session.enabled_question_types
            is_mastered = (
                session_card.consecutive_correct >= 2
                and (not written_required or session_card.has_written_correct)
            )
            session_card.state = (
                LearnSessionCard.State.MASTERED if is_mastered else LearnSessionCard.State.LEARNING
            )
        else:
            session_card.incorrect_count += 1
            session_card.consecutive_correct = 0
            session_card.state = LearnSessionCard.State.LEARNING
            is_mastered = False
        session_card.save()

        rng = rng or random.SystemRandom()
        retry_delay = rng.randint(2, 4) if not is_correct else None
        _rebuild_queue(session, session_card, retry_delay=retry_delay)

        if not is_correct or is_mastered:
            _sync_card_progress(
                session.user,
                question.card,
                is_mastered=is_mastered,
                answered_at=answered_at,
            )

        if is_mastered:
            session.mastered_cards += 1
        if session.mastered_cards == session.total_cards:
            session.status = LearnSession.Status.COMPLETED
            session.completed_at = answered_at
        session.updated_at = answered_at
        session.save(update_fields=['mastered_cards', 'status', 'completed_at', 'updated_at'])
        return question
