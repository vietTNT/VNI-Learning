"""Build exams from source cards; shuffle immutable snapshots for each attempt."""
import random
import re
import unicodedata

from django.db import transaction
from rest_framework.exceptions import ValidationError

from api.models import Card, TestQuestion, TestSession
from api.services.card_examples import clean_highlight, read_examples
from api.services.answer_matching import fallback_answer_spec
from api.services.learn import meaning_alternatives, normalize_answer
from api.services.test_mode import _choice_payload
from api.services.cloze_reading import kana_text, masked_sentence_reading


QUESTION_TYPES = (
    'multiple_choice', 'true_false', 'written',
    'hiragana_to_kanji', 'kanji_to_hiragana', 'cloze',
)
TYPE_LABELS = dict(zip(QUESTION_TYPES, (
    'Trắc nghiệm', 'Đúng / Sai', 'Nhập đáp án',
    'Hiragana → Kanji', 'Kanji → Hiragana', 'Điền từ vào chỗ trống',
)))


def hiragana(text):
    value = unicodedata.normalize('NFKC', text).strip()
    value = ''.join(chr(ord(c) - 0x60) if 'ァ' <= c <= 'ヶ' else c for c in value)
    return value if re.fullmatch(r'[ぁ-ゖー]+', value) else ''


def cloze(card, *, with_metadata=False):
    for example in read_examples(card):
        sentence = example['sentence'].strip()
        translation = example.get('translation', '').strip()
        if not translation:
            continue
        try:
            highlight = clean_highlight(example.get('highlight'), sentence)
        except ValueError:
            continue
        if highlight:
            start, end = highlight['start'], highlight['end']
            answer = sentence[start:end]
        else:
            answer = card.front_content.strip()
            if not answer or sentence.count(answer) != 1:
                continue
            start = sentence.index(answer)
            end = start + len(answer)
            # Do not blank a substring inside a larger kanji compound. Inflected
            # or otherwise ambiguous spans require an explicit source highlight.
            if ((start and re.search(r'[\u3400-\u9fff]', sentence[start - 1]) and re.match(r'[\u3400-\u9fff]', answer))
                    or (end < len(sentence) and re.search(r'[\u3400-\u9fff]', sentence[end]) and re.search(r'[\u3400-\u9fff]$', answer))):
                continue
            if not re.search(r'[\u3400-\u9fff]', answer):
                if ((start and re.match(r'[ぁ-ゖァ-ヶ]', sentence[start - 1]))
                        or (end < len(sentence) and re.match(r'[ぁ-ゖァ-ヶ]', sentence[end]))):
                    continue
        if not sentence[:start].strip() and not sentence[end:].strip():
            continue
        blank = (sentence[:start] + '＿＿＿' + sentence[end:], answer, translation)
        if not with_metadata:
            return blank
        return {
            'prompt': blank[0], 'answer': answer, 'detail': translation,
            'prompt_reading': masked_sentence_reading(sentence, example.get('reading', ''), start, end),
            'explanation': {
                'sentence': sentence, 'sentence_reading': kana_text(example.get('reading', '')),
                'sentence_translation': translation, 'vocabulary': card.front_content.strip(),
                'vocabulary_reading': kana_text(card.front_reading), 'vocabulary_meaning': card.back_content.strip(),
            },
        }
    return None


def _prompt_key(row):
    prompt = normalize_answer(row['prompt'])
    # Identical blank sentences can ask for different words when their translated
    # meanings differ, so their visible hints are part of the question identity.
    return (prompt, normalize_answer(row['detail'])) if row['kind'] == 'cloze' else (prompt, '')


def build_question_bank(decks, types, count, *, rng=None, eligible_card_ids=None):
    """Build validated rows; count=None returns all eligible rows for learning.

    Eligibility restricts prompts while all readable source cards remain usable
    as distractors, including cards outside the learner's progress scope.
    """
    rng = rng or random.SystemRandom()
    cards = list(Card.objects.filter(deck__in=decks).prefetch_related('examples').order_by('id')[:10001])
    if len(cards) > 10000:
        raise ValidationError({'detail': 'Phạm vi tối đa 10.000 thẻ. Hãy chọn ít bộ thẻ hơn.'})
    if count is not None and count > len(cards):
        raise ValidationError({'detail': f'Đã chọn {len(cards)} từ vựng. Số câu tối đa là {len(cards)}.'})
    pools = {kind: [] for kind in types}
    for card in cards:
        front, back = card.front_content.strip(), card.back_content.strip()
        reading = hiragana(card.front_reading)
        if not front or not back:
            continue
        for kind in types:
            row = {'card_id': card.pk, 'kind': kind, 'prompt': front, 'answer': back,
                   'detail': '', 'question_type': kind, 'distractors': []}
            if kind in ('hiragana_to_kanji', 'kanji_to_hiragana'):
                if (not reading or not re.search(r'[\u3400-\u9fff]', front)
                        or not re.fullmatch(r'[\u3400-\u9fffぁ-ゖァ-ヶ々ー]+', front)):
                    continue
                row.update(question_type='multiple_choice',
                           prompt=reading if kind == 'hiragana_to_kanji' else front,
                           answer=front if kind == 'hiragana_to_kanji' else reading)
            elif kind == 'cloze':
                blank = cloze(card, with_metadata=True)
                if not blank:
                    continue
                row.update(**blank, question_type='multiple_choice')
            pools[kind].append(row)

    # Answers belonging to identical prompts (including homophones) can never
    # become distractors for that prompt.
    for kind, rows in pools.items():
        valid = []
        answers_by_prompt = {}
        answer_options = {}
        meanings_by_answer = {}
        for row in rows:
            answers_by_prompt.setdefault(_prompt_key(row), set()).update(meaning_alternatives(row['answer']))
            answer_options.setdefault(normalize_answer(row['answer']), (row['answer'], meaning_alternatives(row['answer'])))
            if kind == 'cloze':
                meanings_by_answer.setdefault(normalize_answer(row['answer']), set()).update(meaning_alternatives(row['explanation']['vocabulary_meaning']))
        if kind == 'cloze':
            # Base-form gaps can also use vocabulary from cards without examples.
            for card in cards:
                text = card.front_content.strip()
                if text:
                    answer_options.setdefault(normalize_answer(text), (text, meaning_alternatives(text)))
                    meanings_by_answer.setdefault(normalize_answer(text), set()).update(meaning_alternatives(card.back_content))
        options = list(answer_options.items())
        rng.shuffle(options)
        unique_rows = set()
        rng.shuffle(rows)
        for row in rows:
            if eligible_card_ids is not None and row['card_id'] not in eligible_card_ids:
                continue
            key = _prompt_key(row)
            if key in unique_rows:
                continue
            if row['question_type'] in ('multiple_choice', 'true_false'):
                excluded = answers_by_prompt[key]
                candidates = []
                for _, (text, alternatives) in options:
                    if alternatives & excluded:
                        continue
                    if kind == 'cloze' and meaning_alternatives(row['explanation']['vocabulary_meaning']) & meanings_by_answer.get(normalize_answer(text), set()):
                        continue
                    candidates.append(text)
                    if len(candidates) == 3:
                        break
                if len(candidates) < (3 if row['question_type'] == 'multiple_choice' else 1):
                    continue
                rng.shuffle(candidates)
                row['distractors'] = candidates[:3]
            unique_rows.add(key)
            valid.append(row)
            if len(valid) == count:
                break
        rng.shuffle(valid)
        pools[kind] = valid
    missing = [TYPE_LABELS[kind] for kind in types if not pools[kind]]
    if missing:
        raise ValidationError({'detail': 'Không đủ dữ liệu hợp lệ cho: ' + ', '.join(missing) + '. Trắc nghiệm cần ít nhất 4 đáp án khác nhau; điền từ cần câu ví dụ có bản dịch và từ xác định được.'})
    available = sum(len(rows) for rows in pools.values())
    if count is None:
        count = available
    if count > available:
        raise ValidationError({'detail': f'Chỉ có {available} câu hợp lệ trong phạm vi đã chọn. Hãy giảm số câu hoặc chọn thêm bộ thẻ.'})
    bank = []
    while len(bank) < count:
        for kind in types:
            if pools[kind] and len(bank) < count:
                bank.append(pools[kind].pop())
    return bank


@transaction.atomic
def start_exam(exam, user, *, rng=None):
    rng = rng or random.SystemRandom()
    rows = [dict(row) for row in exam.question_bank]
    legacy = [row for row in rows if row['kind'] == 'cloze' and row['question_type'] != 'multiple_choice']
    if legacy:
        cards = {card.pk: card for card in Card.objects.filter(deck__in=exam.source_decks.all()).prefetch_related('examples')}
        candidates = {normalize_answer(text): text for text in [row['answer'] for row in legacy] + [card.front_content.strip() for card in cards.values()] if text.strip()}
        for row in legacy:
            card = cards.get(row['card_id'])
            metadata = cloze(card, with_metadata=True) if card else None
            if metadata and metadata['prompt'] == row['prompt'] and metadata['answer'] == row['answer'] and metadata['detail'] == row['detail']:
                row.update(metadata)
            excluded = set().union(*(meaning_alternatives(other['answer']) for other in legacy if _prompt_key(other) == _prompt_key(row)))
            if metadata:
                excluded.update(*(meaning_alternatives(other.front_content) for other in cards.values()
                                  if meaning_alternatives(other.back_content) & meaning_alternatives(card.back_content)))
            distractors = [text for text in candidates.values() if not meaning_alternatives(text) & excluded]
            if len(distractors) < 3:
                raise ValidationError({'detail': 'Đề điền từ cũ chưa đủ 4 lựa chọn. Hãy tạo lại đề với thêm bộ thẻ.'})
            rng.shuffle(distractors)
            row.update(question_type='multiple_choice', distractors=distractors[:3])
        exam.question_bank = rows
        exam.save(update_fields=['question_bank'])
    rng.shuffle(rows)
    session = TestSession.objects.create(
        user=user, exam=exam, direction='front_to_back',
        enabled_question_types=exam.question_types,
        requested_question_count=len(rows), actual_question_count=len(rows), option_count=4,
    )
    existing_ids = set(Card.objects.filter(pk__in=[row['card_id'] for row in rows]).values_list('pk', flat=True))
    questions = []
    for position, row in enumerate(rows):
        choices, correct_id = [], ''
        presented = row['detail']
        expected = None
        if row['question_type'] == 'multiple_choice':
            choices, correct_id = _choice_payload(row['answer'], row['distractors'], option_count=4, shuffle=True, rng=rng)
        elif row['question_type'] == 'true_false':
            expected = rng.choice([True, False])
            presented = row['answer'] if expected else rng.choice(row['distractors'])
        questions.append(TestQuestion(
            session=session, card_id=row['card_id'] if row['card_id'] in existing_ids else None,
            position=position, question_type=row['question_type'], direction='front_to_back',
            exam_question_type=row['kind'], prompt_snapshot=row['prompt'],
            prompt_reading_snapshot=row.get('prompt_reading', ''),
            explanation_snapshot=row.get('explanation', {
                'sentence': row['prompt'].replace('＿＿＿', row['answer'], 1),
                'sentence_translation': row['detail'],
            } if row['kind'] == 'cloze' else {}),
            presented_answer_snapshot=presented, correct_answer_snapshot=row['answer'],
            accepted_answers_snapshot=fallback_answer_spec(
                canonical_answer=row['answer'],
                question_direction='back_to_front' if row['kind'] == 'cloze' else 'front_to_back',
            ).to_snapshot(),
            choices=choices, correct_choice_id=correct_id, expected_boolean=expected,
        ))
    TestQuestion.objects.bulk_create(questions)
    return session
