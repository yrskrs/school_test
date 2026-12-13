import datetime as dt
import random
import string
from typing import Optional

from sqlalchemy.orm import Session

from app import crud, models
from app.config import settings


def generate_access_code(db: Session, reserved: Optional[set] = None) -> str:
    """
    Генерує унікальний цифровий код доступу до тесту.
    Довжина визначається в config.ACCESS_CODE_LENGTH.
    """
    reserved = reserved or set()
    for _ in range(40):
        code = "".join(
            random.choices(string.digits, k=settings.ACCESS_CODE_LENGTH)
        )
        if code not in reserved and not crud.get_session_by_code(db, code) and not crud.get_sessions_by_shared_code(db, code):
            return code
    # Fallback: додаємо літери якщо всі числові зайняті
    for _ in range(20):
        code = "".join(random.choices(string.ascii_uppercase + string.digits, k=8))
        if code not in reserved and not crud.get_session_by_code(db, code) and not crud.get_sessions_by_shared_code(db, code):
            return code
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=10))


def _resolve_subject_id(db: Session, test: Optional[models.Test]) -> Optional[int]:
    from sqlalchemy import func
    if test and test.subject:
        subj = db.query(models.RosterSubject).filter(
            func.lower(func.trim(models.RosterSubject.name)) == func.lower(func.trim(test.subject))
        ).first()
        if subj:
            return subj.id
    return None


def start_new_session(
    db: Session,
    test_id: int,
    lesson_date: Optional[str] = None,
    class_name: Optional[str] = None,
    scheduled_start_at: Optional[dt.datetime] = None,
    shared_code: Optional[str] = None,
) -> models.TestSession:
    from fastapi import HTTPException
    from app.services.roster_service import resolve_roster_class
    from app.time_utils import stored_now, kyiv_time
    test = crud.get_test_by_id(db, test_id)
    effective_class = class_name
    if effective_class is None and test and len(test.target_classes) == 1:
        effective_class = test.target_classes[0]
    group, error = resolve_roster_class(db, test, explicit_class_name=effective_class)
    if error:
        raise HTTPException(409, error)
    code = generate_access_code(db)
    if not lesson_date:
        lesson_date = kyiv_time(stored_now()).date().isoformat()
    subject_id = _resolve_subject_id(db, test)
    saved_class_name = (group.name if group else (effective_class.strip() if effective_class else None)) or None
    return crud.create_session(
        db,
        test_id=test_id,
        access_code=code,
        roster_class_id=group.id if group else None,
        lesson_date=lesson_date,
        roster_subject_id=subject_id,
        class_name=saved_class_name[:50] if saved_class_name else None,
        scheduled_start_at=scheduled_start_at,
        shared_code=shared_code,
    )


def start_launch_sessions(
    db: Session,
    test: models.Test,
    entries: list[dict],
    link_mode: str = "separate",
) -> tuple[list[models.TestSession], Optional[str]]:
    """Atomically validate and launch one or more sessions (per class) with optional shared code."""
    from fastapi import HTTPException
    from app.services.roster_service import resolve_roster_class
    from app.time_utils import stored_now, kyiv_time

    if not entries:
        raise HTTPException(400, "Оберіть хоча б один клас для запуску тесту.")

    default_date = kyiv_time(stored_now()).date().isoformat()
    subject_id = _resolve_subject_id(db, test)

    prepared = []
    reserved_codes = set()
    for entry in entries:
        cls_name = (entry.get("class_name") or "").strip() or None
        group, error = resolve_roster_class(db, test, explicit_class_name=cls_name or "")
        if error:
            prefix = f"{cls_name}: " if cls_name else ""
            raise HTTPException(409, f"{prefix}{error}")
        code = generate_access_code(db, reserved=reserved_codes)
        reserved_codes.add(code)
        lesson_date = entry.get("lesson_date") or default_date
        scheduled_start_at = entry.get("scheduled_start_at")
        saved_class_name = (group.name if group else cls_name) or None
        prepared.append({
            "test_id": test.id,
            "access_code": code,
            "roster_class_id": group.id if group else None,
            "lesson_date": lesson_date,
            "roster_subject_id": subject_id,
            "class_name": saved_class_name[:50] if saved_class_name else None,
            "scheduled_start_at": scheduled_start_at,
        })

    shared_code = None
    if link_mode == "single" and len(prepared) >= 1:
        shared_code = generate_access_code(db, reserved=reserved_codes)

    sessions = []
    for item in prepared:
        session = models.TestSession(
            **item,
            shared_code=shared_code,
        )
        db.add(session)
        sessions.append(session)
    db.commit()
    for session in sessions:
        db.refresh(session)
    return sessions, shared_code


def find_active_session(db: Session, access_code: str) -> Optional[models.TestSession]:
    return crud.get_session_by_code(db, access_code)


def find_active_sessions_by_shared_code(db: Session, shared_code: str) -> list[models.TestSession]:
    return crud.get_sessions_by_shared_code(db, shared_code)
