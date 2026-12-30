"""Parsing and append-only merging for staff bulk example imports."""
import re

from api.services.card_examples import clean_examples, MAX_EXAMPLES

MAX_GROUPS = 500


def parse_groups(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 500_000:
        raise ValueError('Nhập từ 1 đến 500.000 ký tự.')
    blocks = re.split(r'^\s*---\s*$', text.replace('\r\n', '\n'), flags=re.MULTILINE)
    groups = []
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        group = {'word': lines[0], 'examples': [], 'errors': []}
        for line in lines[1:]:
            match = re.match(r'^(Câu|Đọc|Nghĩa):\s*(.*)$', line, re.IGNORECASE)
            if not match:
                group['errors'].append('Dùng nhãn Câu:, Đọc:, Nghĩa:; ngăn nhóm từ bằng --- .')
                continue
            key = {'câu': 'sentence', 'đọc': 'reading', 'nghĩa': 'translation'}[match[1].lower()]
            if key == 'sentence':
                group['examples'].append({'sentence': match[2]})
            elif not group['examples']:
                group['errors'].append('Cần có dòng Câu: trước Đọc: hoặc Nghĩa:.')
            elif key in group['examples'][-1]:
                group['errors'].append(f'Nhãn {match[1]} bị lặp trong cùng câu.')
            else:
                group['examples'][-1][key] = match[2]
        groups.append(group)
    if not groups or len(groups) > MAX_GROUPS:
        raise ValueError(f'Mỗi lần nhập tối đa {MAX_GROUPS} nhóm từ.')
    return groups


def prepare_examples(values, word):
    if not isinstance(values, list) or not values or len(values) > MAX_EXAMPLES:
        raise ValueError('Mỗi nhóm cần từ 1 đến 20 câu ví dụ.')
    prepared, warnings = [], []
    for index, raw in enumerate(values, start=1):
        if not isinstance(raw, dict) or not isinstance(raw.get('sentence'), str):
            raise ValueError(f'Câu {index}: thiếu câu gốc.')
        item = dict(raw)
        sentence = item['sentence'].strip()
        if '[[' in sentence or ']]' in sentence:
            if sentence.count('[[') != 1 or sentence.count(']]') != 1:
                raise ValueError(f'Câu {index}: chỉ dùng một cặp [[...]] để đánh dấu.')
            start, end = sentence.find('[['), sentence.find(']]')
            if end <= start + 2:
                raise ValueError(f'Câu {index}: đoạn [[...]] không hợp lệ.')
            marked = sentence[start + 2:end]
            sentence = sentence[:start] + marked + sentence[end + 2:]
            shift = len(sentence) - len(sentence.lstrip())
            item['highlight'] = {'start': start - shift, 'end': start - shift + len(marked), 'text': marked}
        elif 'highlight' not in item and word and sentence.count(word) == 1:
            start = sentence.index(word)
            item['highlight'] = {'start': start, 'end': start + len(word), 'text': word}
        item['sentence'] = sentence.strip()
        if not item['sentence']:
            raise ValueError(f'Câu {index}: thiếu câu gốc.')
        if not item.get('highlight'):
            warnings.append(f'Câu {index}: chưa đánh dấu; có thể chọn đoạn từ trong phần chỉnh sửa.')
        prepared.append(item)
    return clean_examples(prepared, allow_reading=True, allow_highlight=True), warnings


def merge_examples(existing, incoming, supplement=False):
    merged = [dict(item) for item in existing]
    lookup = {item['sentence'].strip().casefold(): item for item in merged}
    added, updated, skipped = 0, 0, 0
    for item in incoming:
        key = item['sentence'].strip().casefold()
        previous = lookup.get(key)
        if previous is None:
            entry = dict(item)
            merged.append(entry)
            lookup[key] = entry
            added += 1
        elif supplement:
            changed = False
            for field in ('reading', 'translation', 'highlight'):
                # Offsets belong to the exact sentence, not a casefold match.
                if field == 'highlight' and previous['sentence'] != item['sentence']:
                    continue
                if not previous.get(field) and item.get(field):
                    previous[field] = item[field]
                    changed = True
            updated += int(changed)
            skipped += int(not changed)
        else:
            skipped += 1
    if len(merged) > MAX_EXAMPLES:
        raise ValueError(f'Thẻ sẽ có {len(merged)} câu, vượt giới hạn 20. Hãy bỏ bớt câu mới.')
    return merged, {'added': added, 'updated': updated, 'skipped': skipped}
