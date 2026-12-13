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


def class_match_prefilter(class_name, *, session_model, test_model, roster_model):
    """SQL prefilter for a single class label.

    The journal and list views attribute an attempt to a class through
    ``display_class_name`` (roster class, then session class, then test class) or
    through a legacy multi-class session that only names classes on the test.
    JSON containment is not portable across SQLite/PostgreSQL, so this returns a
    superset and callers keep their exact Python check.
    """
    from sqlalchemy import and_, or_

    no_explicit_class = and_(
        session_model.class_name.is_(None),
        session_model.roster_class_id.is_(None),
    )
    return or_(
        roster_model.name == class_name,
        session_model.class_name == class_name,
        test_model.class_name == class_name,
        and_(
            no_explicit_class,
            or_(
                test_model.class_name.contains(class_name),
                test_model.class_names.is_not(None),
            ),
        ),
    )


def collect_teacher_classes(db, teacher_id):
    """Unique class labels a teacher can filter by, without loading whole ORM rows."""
    from app import models

    names = set()

    def add_many(raw):
        for part in str(raw or '').split(','):
            cleaned = part.strip()
            if cleaned:
                names.add(cleaned)

    for (raw_names,) in db.query(models.Test.class_names).filter(
        models.Test.teacher_id == teacher_id
    ).all():
        if isinstance(raw_names, list):
            for item in raw_names:
                add_many(item)
    for (raw_name,) in db.query(models.Test.class_name).filter(
        models.Test.teacher_id == teacher_id
    ).distinct().all():
        add_many(raw_name)
    for (raw_name,) in db.query(models.TestSession.class_name).join(models.Test).filter(
        models.Test.teacher_id == teacher_id
    ).distinct().all():
        add_many(raw_name)
    for (roster_name,) in db.query(models.RosterClass.name).join(
        models.TestSession, models.TestSession.roster_class_id == models.RosterClass.id
    ).join(models.Test, models.TestSession.test_id == models.Test.id).filter(
        models.Test.teacher_id == teacher_id
    ).distinct().all():
        add_many(roster_name)
    return sorted(names)
