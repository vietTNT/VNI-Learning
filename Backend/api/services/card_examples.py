MAX_EXAMPLE_LENGTH = 2000
MAX_EXAMPLES = 20


def clean_highlight(value, sentence):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('Đoạn đánh dấu không hợp lệ.')
    start, end, text = value.get('start'), value.get('end'), value.get('text')
    if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(sentence)
            or not isinstance(text, str) or not text.strip() or sentence[start:end] != text):
        raise ValueError('Đoạn đánh dấu không khớp câu ví dụ. Hãy chọn lại đoạn từ.')
    return {'start': start, 'end': end, 'text': text}


def clean_reading(value):
    # A reading can retain Katakana, Kanji, digits and names from the source.
    # Apply text safety/length limits, not a Hiragana-only alphabet restriction.
    return clean_example(value)


def clean_example(value):
    """Validate optional user text without coercing objects into strings."""
    if not isinstance(value, str):
        raise ValueError('Câu ví dụ và bản dịch phải là văn bản.')
    value = value.strip()
    if len(value) > MAX_EXAMPLE_LENGTH:
        raise ValueError(f'Câu ví dụ và bản dịch tối đa {MAX_EXAMPLE_LENGTH} ký tự.')
    if '\x00' in value:
        raise ValueError('Câu ví dụ hoặc bản dịch chứa ký tự không hợp lệ.')
    return value


def clean_ai_examples(sentence, translation):
    """Discard malformed optional AI content while preserving vocabulary."""
    try:
        sentence = clean_example(sentence)
    except ValueError:
        sentence = ''
    if not sentence:
        return '', ''
    try:
        translation = clean_example(translation)
    except ValueError:
        translation = ''
    return sentence, translation


def clean_examples(values, *, ai=False, allow_reading=False, allow_highlight=False):
    """Normalize ordered pairs. Malformed AI examples never discard a word."""
    if not isinstance(values, list):
        if ai:
            return []
        raise ValueError('Danh sách câu ví dụ không hợp lệ.')
    if len(values) > MAX_EXAMPLES and not ai:
        raise ValueError(f'Mỗi thẻ tối đa {MAX_EXAMPLES} câu ví dụ.')
    result, seen = [], set()
    for index, item in enumerate(values[:MAX_EXAMPLES * 5], start=1):
        try:
            if not isinstance(item, dict):
                raise ValueError('Câu ví dụ phải gồm câu gốc và bản dịch.')
            if ai:
                sentence, translation = clean_ai_examples(item.get('sentence', ''), item.get('translation', ''))
            else:
                sentence = clean_example(item.get('sentence', ''))
                translation = clean_example(item.get('translation', ''))
            if not sentence:
                if translation or (allow_reading and item.get('reading')) or (allow_highlight and item.get('highlight')):
                    raise ValueError('Hãy nhập câu ví dụ trước khi nhập bản dịch.')
                continue
            key = sentence.casefold()
            if key not in seen:
                result.append({'sentence': sentence, 'translation': translation,
                               **({'highlight': clean_highlight(item['highlight'], sentence)} if allow_highlight and 'highlight' in item else {}),
                               **({'reading': clean_reading(item['reading'])} if allow_reading and 'reading' in item else {})})
                seen.add(key)
                if len(result) == MAX_EXAMPLES:
                    break
        except ValueError as exc:
            if not ai:
                raise ValueError(f'Câu {index}: {exc}') from exc
    return result


def read_examples(card):
    rows = [{'sentence': row.sentence, 'translation': row.translation,
             **({'highlight': row.highlight} if row.highlight is not None else {}),
             **({'reading': row.reading} if row.reading else {})} for row in card.examples.all()]
    if not rows and card.example_sentence.strip():
        rows = [{'sentence': card.example_sentence, 'translation': card.example_translation}]
    return rows


def examples_from_payload(payload, *, card=None, sentence_key='example_sentence', allow_reading=False, allow_highlight=False):
    if 'examples' in payload:
        return clean_examples(payload['examples'], allow_reading=allow_reading, allow_highlight=allow_highlight)
    current = read_examples(card) if card is not None else []
    first = current[0] if current else {'sentence': '', 'translation': ''}
    first = {
        'sentence': payload.get(sentence_key, first['sentence']),
        'translation': payload.get('example_translation', first['translation']),
        **({'reading': first.get('reading', '')} if allow_reading else {}),
    }
    return clean_examples([first, *current[1:]], allow_reading=allow_reading)


def replace_examples(card, values, *, save=True):
    """Caller holds the card lock/transaction; compatibility fields mirror row 0."""
    from api.models import CardExample
    # Ordinary editors do not own the reading field. Preserve it when the
    # sentence is unchanged; changed sentences require a fresh admin reading.
    existing_readings = {row.sentence: row.reading for row in card.examples.all()}
    existing_highlights = {row.sentence: row.highlight for row in card.examples.all()}
    card.examples.all().delete()
    CardExample.objects.bulk_create([
        CardExample(card=card, position=index, **{**item,
            'reading': item.get('reading', existing_readings.get(item['sentence'], '')),
            'highlight': item.get('highlight', existing_highlights.get(item['sentence'])),
        })
        for index, item in enumerate(values)
    ])
    getattr(card, '_prefetched_objects_cache', {}).pop('examples', None)
    first = values[0] if values else {'sentence': '', 'translation': ''}
    card.example_sentence, card.example_translation = first['sentence'], first['translation']
    if save:
        card.save(update_fields=['example_sentence', 'example_translation'])


def bulk_store_examples(cards, payloads):
    """Persist children after bulk card creation inside the creator transaction."""
    from api.models import Card, CardExample
    rows = []
    for card, payload in zip(cards, payloads, strict=True):
        values = examples_from_payload(payload, sentence_key='example')
        rows.extend(CardExample(card=card, position=i, **value) for i, value in enumerate(values))
        first = values[0] if values else {'sentence': '', 'translation': ''}
        card.example_sentence, card.example_translation = first['sentence'], first['translation']
    CardExample.objects.bulk_create(rows, batch_size=500)
    Card.objects.bulk_update(cards, ['example_sentence', 'example_translation'], batch_size=500)
