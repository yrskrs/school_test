"""Filter and paginate teacher lists in SQL instead of loading every attempt."""

import math

from sqlalchemy import case, func, or_
from sqlalchemy.orm import joinedload

from app import models
from app.services.class_labels import class_match_prefilter
from app.services.roster_service import teacher_roster_classes


def test_class_choices(db, teacher, current_class=None):
    """Combine profile names, native lists and own journal imports for test forms."""
    names = [name.strip() for name in (teacher.classes or '').split(',') if name.strip()]
    names.extend(group.name for group in teacher_roster_classes(db, teacher.id))
    # Existing tests can predate imports or retain an old class label after a rename.
    if current_class:
        if isinstance(current_class, str):
            names.extend(c.strip() for c in current_class.split(',') if c.strip())
        else:
            for item in current_class:
                cleaned = str(item or '').strip()
                if cleaned:
                    names.append(cleaned)
    return list(dict.fromkeys(names))


def _test_matches_class(test_obj, class_filter):
    return class_filter in test_obj.target_classes or (test_obj.class_name or '').strip() == class_filter


def build_list(db, teacher_id, kind, *, page, per_page, tab, search, class_filter, state, sort='newest'):
    tab = "archive" if tab == "archive" else "active"
    per_page = per_page if per_page in (10, 20, 50, 100) else 20
    search = search.strip()[:100]
    state = state if state in ("all", "running", "finished") else "all"
    sort = sort if sort in ('newest', 'oldest', 'title', 'code') else 'newest'
    test = models.Test
    session = models.TestSession
    if kind == "tests":
        base = db.query(test).filter(test.teacher_id == teacher_id)
        archive_field = test.is_archived
    else:
        base = db.query(session).join(test).filter(test.teacher_id == teacher_id)
        archive_field = session.is_archived
    active_count = base.filter(archive_field.is_(False)).count()
    archive_count = base.filter(archive_field.is_(True)).count()
    class_set = set()
    def add_class_items(raw_class_name, raw_class_names):
        if isinstance(raw_class_names, list) and raw_class_names:
            for item in raw_class_names:
                cleaned = str(item or '').strip()
                if cleaned:
                    class_set.add(cleaned)
        elif raw_class_name:
            for part in raw_class_name.split(','):
                cleaned = part.strip()
                if cleaned:
                    class_set.add(cleaned)

    if kind == "sessions":
        # One query for test-level and session-level class labels. Do not add
        # DISTINCT here: tests.class_names is JSON and PostgreSQL has no equality
        # operator for json. class_set de-duplicates the rows in Python instead.
        for row_class_name, row_class_names, row_sess_cls, row_roster_cls in db.query(
            test.class_name, test.class_names, session.class_name, models.RosterClass.name
        ).select_from(test).outerjoin(session).outerjoin(
            models.RosterClass, session.roster_class_id == models.RosterClass.id
        ).filter(test.teacher_id == teacher_id).all():
            add_class_items(row_class_name, row_class_names)
            for extra_cls in (row_sess_cls, row_roster_cls):
                if extra_cls and extra_cls.strip():
                    class_set.add(extra_cls.strip())
    else:
        for row_class_name, row_class_names in db.query(test.class_name, test.class_names).filter(
            test.teacher_id == teacher_id
        ).all():
            add_class_items(row_class_name, row_class_names)
    classes = sorted(class_set)
    query = base.filter(archive_field.is_(tab == "archive"))
    if search:
        sqlite = db.bind.dialect.name == "sqlite"
        search_value = search.casefold() if sqlite else search
        pattern = "%" + search_value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        def contains(column):
            return func.unicode_casefold(column).like(pattern, escape="\\") if sqlite else column.ilike(pattern, escape="\\")
        terms = [contains(test.title), contains(test.subject)]
        if kind == "sessions":
            terms.append(contains(session.access_code))
            terms.append(contains(session.shared_code))
        query = query.filter(or_(*terms))
    if class_filter:
        # Narrow rows in SQL, then keep the exact Python attribution check.
        if kind == "tests":
            query = query.filter(or_(
                test.class_name == class_filter,
                test.class_name.contains(class_filter),
                test.class_names.is_not(None),
            ))
            matching_ids = [
                item.id for item in query.all()
                if _test_matches_class(item, class_filter)
            ]
            query = query.filter(test.id.in_(matching_ids)) if matching_ids else query.filter(test.id == -1)
        else:
            query = query.outerjoin(
                models.RosterClass, session.roster_class_id == models.RosterClass.id
            ).filter(class_match_prefilter(
                class_filter,
                session_model=models.TestSession,
                test_model=test,
                roster_model=models.RosterClass,
            ))
            matching_ids = [
                item.id for item in query.options(joinedload(session.test), joinedload(session.roster_class)).all()
                if (item.display_class_name or '').strip() == class_filter or _test_matches_class(item.test, class_filter)
            ]
            query = query.filter(session.id.in_(matching_ids)) if matching_ids else query.filter(session.id == -1)
    if kind == "sessions" and state != "all":
        query = query.filter(session.is_active.is_(state == "running"))
    total = query.count()
    pages = max(1, math.ceil(total / per_page))
    page = max(1, min(page, pages))
    if kind == "tests":
        rows = query.order_by(test.created_at.desc(), test.id.desc()).offset((page - 1) * per_page).limit(per_page).all()
        ids = [item.id for item in rows]
        counts = dict(db.query(models.Question.test_id, func.count(models.Question.id)).filter(
            models.Question.test_id.in_(ids)
        ).group_by(models.Question.test_id).all()) if ids else {}
        running = dict(db.query(session.test_id, func.count(session.id)).filter(
            session.test_id.in_(ids), session.is_active.is_(True)
        ).group_by(session.test_id).all()) if ids else {}
        items = [{"test": item, "question_count": counts.get(item.id, 0),
                  "active_session_count": running.get(item.id, 0)} for item in rows]
    else:
        title_column = func.unicode_casefold(test.title) if db.bind.dialect.name == 'sqlite' else func.lower(test.title)
        orders = {'newest': (session.started_at.desc(),), 'oldest': (session.started_at.asc(),),
                  'title': (title_column.asc(),), 'code': (session.access_code.asc(),)}
        rows = query.options(joinedload(session.test), joinedload(session.roster_class)).order_by(
            session.is_active.desc(), *orders[sort], session.id.desc()
        ).offset((page - 1) * per_page).limit(per_page).all()
        ids = [item.id for item in rows]
        attempt = models.StudentAttempt
        counts = {row[0]: (row[1], row[2]) for row in db.query(
            attempt.session_id, func.count(attempt.id), func.sum(case((attempt.status.in_([
                models.AttemptStatus.finished, models.AttemptStatus.timeout, models.AttemptStatus.stopped
            ]), 1), else_=0))
        ).filter(attempt.session_id.in_(ids)).group_by(attempt.session_id).all()} if ids else {}
        items = [{"session": item, "attempt_count": counts.get(item.id, (0, 0))[0],
                  "finished_count": counts.get(item.id, (0, 0))[1]} for item in rows]
    from app.time_utils import stored_now, kyiv_time
    now_kyiv = kyiv_time(stored_now())
    today_iso = now_kyiv.date().isoformat()
    now_kyiv_local = now_kyiv.strftime("%Y-%m-%dT%H:%M")
    return {"tests_with_count" if kind == "tests" else "sessions_data": items,
            "page": kind, "current_page": page, "total_pages": pages, "total_items": total,
            "per_page": per_page, "tab": tab, "search": search, "class_filter": class_filter,
            "state": state, "sort": sort, "classes": classes, "active_count": active_count, "archive_count": archive_count,
            "today_iso": today_iso, "now_kyiv_local": now_kyiv_local}
