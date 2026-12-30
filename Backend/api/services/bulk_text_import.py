import re
import unicodedata
from dataclasses import dataclass

from django.conf import settings


# Keep these defaults in one place, but read Django settings at parse time.  This
# is important for deployments that tune limits via environment variables and
# for tests using override_settings().
DEFAULT_LIMITS = {
    'max_cards': 500,
    'max_characters': 100_000,
    'max_term_length': 255,
    'max_reading_length': 255,
    'max_meaning_length': 2_000,
    'preview_limit': 100,
}
# Backwards-compatible names for callers that used the original module-level
# constants. Parsing itself intentionally uses the dynamic values above.
MAX_CARDS = DEFAULT_LIMITS['max_cards']
MAX_CHARACTERS = DEFAULT_LIMITS['max_characters']
MAX_TERM_LENGTH = DEFAULT_LIMITS['max_term_length']
MAX_READING_LENGTH = DEFAULT_LIMITS['max_reading_length']
MAX_MEANING_LENGTH = DEFAULT_LIMITS['max_meaning_length']
PREVIEW_LIMIT = DEFAULT_LIMITS['preview_limit']


class BulkImportError(Exception):
    def __init__(self, message, code='invalid_bulk_import'):
        self.message = message
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class Schema:
    type: str
    column_count: int


SCHEMAS = {
    'japanese': Schema('japanese', 3),
    'english': Schema('english', 2),
}


def _decode_separator(kind, custom, *, column):
    fixed = {
        ('column', 'tab'): '\t', ('column', 'comma'): ',',
        ('card', 'newline'): '\n', ('card', 'semicolon'): ';',
    }
    group = 'column' if column else 'card'
    if (group, kind) in fixed:
        return fixed[(group, kind)]
    if kind != 'custom':
        raise BulkImportError('Dấu phân cách không hợp lệ.', 'invalid_separator')
    value = str(custom or '')
    value = value.replace('\\t', '\t').replace('\\n', '\n')
    if not 1 <= len(value) <= 5:
        raise BulkImportError('Dấu phân cách tùy chỉnh phải dài từ 1 đến 5 ký tự.', 'invalid_custom_separator')
    if column and value in {'\n', '\r', '\r\n'}:
        raise BulkImportError('Dòng mới không thể dùng làm dấu phân cách cột.', 'invalid_column_separator')
    return value


def _tokenize(text, column_separator, card_separator):
    rows, row, field = [], [], []
    quoted = False
    closed_quote = False
    i = 0
    while i < len(text):
        char = text[i]
        if quoted:
            if char == '"':
                if i + 1 < len(text) and text[i + 1] == '"':
                    field.append('"'); i += 2; continue
                quoted = False; closed_quote = True; i += 1; continue
            field.append(char); i += 1; continue

        if card_separator == '\n' and char in {'\r', '\n'}:
            if char == '\r' and i + 1 < len(text) and text[i + 1] == '\n': i += 1
            row.append(''.join(field)); rows.append(row); row, field = [], []
            closed_quote = False; i += 1; continue
        if card_separator != '\n' and text.startswith(card_separator, i):
            row.append(''.join(field)); rows.append(row); row, field = [], []
            closed_quote = False; i += len(card_separator); continue
        if text.startswith(column_separator, i):
            row.append(''.join(field)); field = []
            closed_quote = False; i += len(column_separator); continue
        if char == '"':
            if field or closed_quote:
                raise BulkImportError('Dấu ngoặc kép không đúng vị trí trong dữ liệu.', 'malformed_quote')
            quoted = True; i += 1; continue
        if closed_quote:
            raise BulkImportError('Dấu ngoặc kép không đúng vị trí trong dữ liệu.', 'malformed_quote')
        field.append(char); i += 1
    if quoted:
        raise BulkImportError('Dấu ngoặc kép trong dữ liệu chưa được đóng.', 'malformed_quote')
    row.append(''.join(field)); rows.append(row)
    return rows


def _normalized(value, *, english=False):
    value = ' '.join(unicodedata.normalize('NFKC', value).strip().split())
    return value.casefold() if english else value


def _is_header(fields, schema):
    values = [_normalized(value, english=True) for value in fields]
    if schema.type == 'japanese' and len(values) >= 3:
        return values[0] in {'kanji', 'từ vựng', 'vocabulary'} and values[1] in {'hiragana', 'reading'} and values[2] in {'nghĩa', 'meaning', 'definition'}
    if schema.type == 'english' and len(values) >= 2:
        return values[0] in {'từ vựng', 'vocabulary', 'word'} and values[1] in {'nghĩa', 'meaning', 'definition'}
    return False


def _looks_binary(text):
    controls = sum(1 for c in text if ord(c) < 32 and c not in '\t\r\n')
    return controls > max(2, len(text) // 100)


def parse_bulk_text(payload):
    max_cards = getattr(settings, 'BULK_IMPORT_MAX_CARDS', DEFAULT_LIMITS['max_cards'])
    max_characters = getattr(settings, 'BULK_IMPORT_MAX_CHARACTERS', DEFAULT_LIMITS['max_characters'])
    max_term_length = getattr(settings, 'BULK_IMPORT_MAX_TERM_LENGTH', DEFAULT_LIMITS['max_term_length'])
    max_reading_length = getattr(settings, 'BULK_IMPORT_MAX_READING_LENGTH', DEFAULT_LIMITS['max_reading_length'])
    max_meaning_length = getattr(settings, 'BULK_IMPORT_MAX_MEANING_LENGTH', DEFAULT_LIMITS['max_meaning_length'])
    preview_limit = getattr(settings, 'BULK_IMPORT_PREVIEW_LIMIT', DEFAULT_LIMITS['preview_limit'])
    schema = SCHEMAS.get(str(payload.get('language_schema') or '').lower())
    if not schema:
        raise BulkImportError('Loại dữ liệu không hợp lệ.', 'invalid_schema')
    raw_text = payload.get('raw_text')
    if not isinstance(raw_text, str):
        raise BulkImportError('Dữ liệu phải là văn bản.', 'invalid_text')
    if len(raw_text) > max_characters:
        raise BulkImportError(f'Dữ liệu vượt quá {max_characters} ký tự.', 'text_too_large')
    if '\x00' in raw_text or _looks_binary(raw_text):
        raise BulkImportError('Dữ liệu chứa ký tự nhị phân không hợp lệ.', 'binary_text')
    text = raw_text.lstrip('\ufeff')
    column_separator = _decode_separator(payload.get('column_separator', 'tab'), payload.get('custom_column_separator'), column=True)
    card_separator = _decode_separator(payload.get('card_separator', 'newline'), payload.get('custom_card_separator'), column=False)
    if column_separator == card_separator:
        raise BulkImportError('Dấu phân cách cột và thẻ không được giống nhau.', 'duplicate_separators')

    records = [row for row in _tokenize(text, column_separator, card_separator) if any(value.strip() for value in row)]
    if len(records) > max_cards:
        raise BulkImportError(f'Dữ liệu vượt quá {max_cards} thẻ.', 'too_many_cards')

    header_skipped = bool(records and _is_header(records[0], schema))
    if header_skipped: records = records[1:]
    cards, seen = [], set()
    for number, raw_fields in enumerate(records, start=2 if header_skipped else 1):
        fields = [value.strip() for value in raw_fields]
        warnings, errors = [], []
        if len(fields) > schema.column_count:
            if column_separator == ',':
                fields = fields[:schema.column_count - 1] + [column_separator.join(fields[schema.column_count - 1:]).strip()]
                warnings.append('Phần nghĩa có nhiều dấu phân cách và đã được tự động ghép lại.')
            else:
                errors.append('Dòng có thừa cột; hãy đặt nội dung chứa dấu phân cách trong ngoặc kép.')
        fields += [''] * max(0, schema.column_count - len(fields))
        front, reading, back = (fields[0], fields[1], fields[2]) if schema.type == 'japanese' else (fields[0], '', fields[1])
        if not front: errors.append('Thiếu Kanji/Từ vựng.' if schema.type == 'japanese' else 'Thiếu từ vựng.')
        if schema.type == 'japanese' and not reading: warnings.append('Thiếu Hiragana. Bạn có thể bổ sung sau.')
        if not back: errors.append('Thiếu nghĩa.')
        if len(front) > max_term_length: errors.append(f'Từ vựng vượt quá {max_term_length} ký tự.')
        if len(reading) > max_reading_length: errors.append(f'Hiragana vượt quá {max_reading_length} ký tự.')
        if len(back) > max_meaning_length: errors.append(f'Nghĩa vượt quá {max_meaning_length} ký tự.')
        if reading and not re.fullmatch(r'[\u3040-\u309f\u30fc・\s]+', reading):
            warnings.append('Cách đọc có Kanji, Latin hoặc ký tự bất thường; hãy kiểm tra lại.')
        key = (_normalized(front), _normalized(reading)) if schema.type == 'japanese' else (_normalized(front, english=True),)
        duplicate = bool(front and key in seen)
        if front: seen.add(key)
        if duplicate: warnings.append('Trùng với thẻ khác trong dữ liệu vừa nhập.')
        status = 'invalid' if errors else 'duplicate' if duplicate else 'warning' if warnings else 'valid'
        cards.append({
            'record_number': number, 'front_content': front, 'front_reading': reading,
            'back_content': back, 'status': status, 'warnings': warnings, 'errors': errors,
        })
    summary = {
        'total': len(cards),
        'valid': sum(card['status'] == 'valid' for card in cards),
        'warning': sum(card['status'] == 'warning' for card in cards),
        'invalid': sum(card['status'] == 'invalid' for card in cards),
        'duplicate': sum(card['status'] == 'duplicate' for card in cards),
    }
    summary['importable'] = summary['valid'] + summary['warning']
    return {
        'schema': {'type': schema.type, 'column_count': schema.column_count},
        'cards': cards, 'summary': summary, 'preview_limit': preview_limit,
        'preview_truncated': len(cards) > preview_limit,
        'messages': ['Đã nhận diện và bỏ qua dòng tiêu đề.'] if header_skipped else [],
    }
