"""Recognize conventional class labels without guessing custom group names."""
import re
import unicodedata

_LOOKALIKES = str.maketrans('ABCEHIKMOPTX', 'АВСЕНІКМОРТХ')


def class_fields(name):
    label = unicodedata.normalize('NFKC', name or '').strip().upper().translate(_LOOKALIKES)
    match = re.fullmatch(r'(1[0-2]|[1-9])\s*[-–—._]?\s*[«"\']?([А-ЯІЇЄҐ]?)\s*[»"\']?', label)
    return {'grade_level': int(match[1]), 'letter': match[2]} if match else None


def same_class_label(left, right):
    first, second = class_fields(left), class_fields(right)
    return first == second if first is not None and second is not None else (left or '').strip() == (right or '').strip()


def format_class_summary(classes, max_length=50):
    if not classes:
        return None
    joined = ', '.join(classes)
    if len(joined) <= max_length:
        return joined
    if len(classes) == 1:
        return joined[:max_length]
    suffix = f' (+{len(classes) - 1})'
    head = classes[0][: max(1, max_length - len(suffix))]
    return f'{head}{suffix}'[:max_length]


def parse_class_selection(class_names=None, class_name=None, custom_class_names=None):
    """Merge multi-select checkboxes, legacy single/comma field, and custom text input."""
    selected = []

    def add_item(raw):
        for part in str(raw or '').split(','):
            cleaned = part.strip()
            if cleaned and cleaned not in selected:
                selected.append(cleaned)

    if class_names:
        for item in class_names:
            add_item(item)
    if class_name:
        add_item(class_name)
    if custom_class_names:
        add_item(custom_class_names)

    return selected, format_class_summary(selected)
