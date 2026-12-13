import json
from datetime import datetime
from app.time_utils import stored_now
from typing import List, Optional

from sqlalchemy.orm import Session, selectinload

from app import models
from app.security import get_password_hash
from app.services.testing_policy import normalize_attempt_settings


# ---------------------------------------------------------------------------
# Teacher CRUD
# ---------------------------------------------------------------------------

def get_teacher_by_username(db: Session, username: str) -> Optional[models.Teacher]:
    return db.query(models.Teacher).filter(models.Teacher.username == username).first()


def get_teacher_by_id(db: Session, teacher_id: int) -> Optional[models.Teacher]:
    return db.query(models.Teacher).filter(models.Teacher.id == teacher_id).first()


def get_all_teachers(db: Session) -> List[models.Teacher]:
    return db.query(models.Teacher).order_by(models.Teacher.id.asc()).all()


def count_teachers(db: Session) -> int:
    return db.query(models.Teacher).count()


def create_teacher(
    db: Session,
    username: str,
    full_name: str,
    password: str,
    subject: Optional[str] = None,
    classes: Optional[str] = None,
    is_active: bool = True,
) -> models.Teacher:
    teacher = models.Teacher(
        username=username,
        full_name=full_name,
        hashed_password=get_password_hash(password),
        subject=subject,
        classes=classes,
        is_active=is_active,
    )
    db.add(teacher)
    db.commit()
    db.refresh(teacher)
    return teacher


def update_teacher_password(db: Session, teacher_id: int, new_password: str) -> Optional[models.Teacher]:
    teacher = get_teacher_by_id(db, teacher_id)
    if not teacher:
        return None
    teacher.hashed_password = get_password_hash(new_password)
    db.commit()
    db.refresh(teacher)
    return teacher


def update_teacher(
    db: Session,
    teacher_id: int,
    full_name: Optional[str] = None,
    subject: Optional[str] = None,
    classes: Optional[str] = None,
    is_active: Optional[bool] = None,
) -> Optional[models.Teacher]:
    teacher = get_teacher_by_id(db, teacher_id)
    if not teacher:
        return None
    if full_name is not None:
        teacher.full_name = full_name
    if subject is not None:
        teacher.subject = subject
    if classes is not None:
        teacher.classes = classes
    if is_active is not None:
        teacher.is_active = is_active
    db.commit()
    db.refresh(teacher)
    return teacher


def delete_teacher(db: Session, teacher_id: int) -> bool:
    teacher = get_teacher_by_id(db, teacher_id)
    if not teacher or teacher.username == 'admin':
        return False
    from sqlalchemy.orm.attributes import flag_modified
    from app.services.roster_backend import Store
    store = Store(db)
    grant_ids = [str(row[0]) for row in db.query(models.GradeExportGrant.id).filter_by(teacher_id=teacher_id)]
    db.query(models.GradeExportGrant).filter_by(teacher_id=teacher_id).delete(synchronize_session=False)
    db.query(models.TeacherLog).filter_by(teacher_id=teacher_id).update(
        {models.TeacherLog.teacher_id: None}, synchronize_session=False,
    )
    for test in db.query(models.Test).filter_by(teacher_id=teacher_id).all():
        db.delete(test)
    imports = store.meta.get('journal_imports', {})
    for key in list(imports):
        if key.startswith(str(teacher_id) + ':'):
            # Preserve independent native rosters and their provenance without
            # assigning an old binding to a reused SQLite teacher ID.
            imports['deleted:' + key] = imports.pop(key)
    store.meta.get('journal_subjects', {}).pop(str(teacher_id), None)
    for key in grant_ids:
        store.meta.get('api_grants_meta', {}).pop(key, None)
        store.meta.get('journal_api_stats', {}).pop(key, None)
    store.state.data = store.meta
    flag_modified(store.state, 'data')
    db.delete(teacher)
    db.commit()
    return True


# ---------------------------------------------------------------------------
# Test CRUD
# ---------------------------------------------------------------------------

def get_tests_by_teacher(db: Session, teacher_id: int, is_archived: bool = False) -> List[models.Test]:
    return (
        db.query(models.Test)
        .filter(models.Test.teacher_id == teacher_id, models.Test.is_archived == is_archived)
        .order_by(models.Test.created_at.desc())
        .all()
    )


def get_test_by_id(db: Session, test_id: int) -> Optional[models.Test]:
    return db.query(models.Test).filter(models.Test.id == test_id).first()


def create_test(db: Session, teacher_id: int, data: dict) -> models.Test:
    normalize_attempt_settings(data)
    questions_data = data.pop("questions", [])
    test = models.Test(teacher_id=teacher_id, **data)
    db.add(test)
    db.flush()  # отримуємо test.id без commit

    for q_data in questions_data:
        options_data = q_data.pop("options", [])
        question = models.Question(test_id=test.id, **q_data)
        db.add(question)
        db.flush()
        for o_data in options_data:
            option = models.AnswerOption(question_id=question.id, **o_data)
            db.add(option)

    db.commit()
    db.refresh(test)
    return test


def update_test(db: Session, test: models.Test, data: dict) -> models.Test:
    from app.services.test_edit_service import preserve_assigned_questions
    preserve_assigned_questions(db, test, data.get('questions', []))
    normalize_attempt_settings(data)
    questions_data = data.pop("questions", [])

    for key, value in data.items():
        setattr(test, key, value)

    existing_q_map = {q.id: q for q in test.questions}
    kept_q_ids = set()

    for q_data in questions_data:
        q_id = q_data.pop("id", None)
        options_data = q_data.pop("options", [])
        
        if q_id and q_id in existing_q_map:
            question = existing_q_map[q_id]
            for k, v in q_data.items():
                setattr(question, k, v)
            kept_q_ids.add(q_id)
        else:
            question = models.Question(test_id=test.id, **q_data)
            db.add(question)
            
        db.flush() # ensure question has ID before adding options
            
        existing_o_map = {o.id: o for o in question.options}
        kept_o_ids = set()

        for o_data in options_data:
            o_id = o_data.pop("id", None)
            if o_id and o_id in existing_o_map:
                option = existing_o_map[o_id]
                for k, v in o_data.items():
                    setattr(option, k, v)
                kept_o_ids.add(o_id)
            else:
                option = models.AnswerOption(question_id=question.id, **o_data)
                db.add(option)
                
        for old_o in question.options:
            if old_o.id not in kept_o_ids:
                db.delete(old_o)

    for old_q in test.questions:
        if old_q.id not in kept_q_ids:
            # Delete any student answers associated to avoid NOT NULL constraint failure
            for ans in old_q.student_answers:
                db.delete(ans)
            db.delete(old_q)

    db.commit()
    db.refresh(test)
    return test


def delete_test(db: Session, test: models.Test) -> None:
    db.delete(test)
    db.commit()


# ---------------------------------------------------------------------------
# TestSession CRUD
# ---------------------------------------------------------------------------

def create_session(
    db: Session,
    test_id: int,
    access_code: str,
    roster_class_id=None,
    lesson_date=None,
    lesson_number=None,
    roster_subject_id=None,
    class_name=None,
    scheduled_start_at=None,
    shared_code=None,
) -> models.TestSession:
    session = models.TestSession(
        test_id=test_id,
        access_code=access_code,
        roster_class_id=roster_class_id,
        lesson_date=lesson_date,
        lesson_number=lesson_number,
        roster_subject_id=roster_subject_id,
        class_name=class_name,
        scheduled_start_at=scheduled_start_at,
        shared_code=shared_code,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


def get_session_by_id(db: Session, session_id: int) -> Optional[models.TestSession]:
    return db.query(models.TestSession).filter(models.TestSession.id == session_id).first()


def get_session_by_code(db: Session, access_code: str) -> Optional[models.TestSession]:
    return (
        db.query(models.TestSession)
        .filter(models.TestSession.access_code == access_code, models.TestSession.is_active == True)
        .first()
    )


def get_sessions_by_shared_code(db: Session, shared_code: str) -> List[models.TestSession]:
    return (
        db.query(models.TestSession)
        .filter(models.TestSession.shared_code == shared_code, models.TestSession.is_active == True)
        .order_by(models.TestSession.id.asc())
        .all()
    )


def get_all_sessions(db: Session, teacher_id: int, is_archived: bool = False) -> List[models.TestSession]:
    return (
        db.query(models.TestSession)
        .join(models.Test)
        .filter(models.Test.teacher_id == teacher_id, models.TestSession.is_archived == is_archived)
        .order_by(models.TestSession.started_at.desc())
        .all()
    )


def get_active_sessions(db: Session, teacher_id: int) -> List[models.TestSession]:
    return (
        db.query(models.TestSession)
        .join(models.Test)
        .filter(models.Test.teacher_id == teacher_id, models.TestSession.is_active == True)
        .all()
    )


def close_session(db: Session, session: models.TestSession) -> models.TestSession:
    session.is_active = False
    session.ended_at = stored_now()
    db.commit()
    db.refresh(session)
    return session


# ---------------------------------------------------------------------------
# StudentAttempt CRUD
# ---------------------------------------------------------------------------

def create_attempt(db: Session, session_id: int, student_name: str, roster_student_id=None, outside_student_id=None) -> models.StudentAttempt:
    attempt = models.StudentAttempt(
        session_id=session_id,
        student_name=student_name,
        roster_student_id=roster_student_id,
        outside_student_id=outside_student_id if not roster_student_id else None,
        status=models.AttemptStatus.not_started,
    )
    db.add(attempt)
    db.commit()
    db.refresh(attempt)
    return attempt


def get_attempt_by_id(db: Session, attempt_id: int) -> Optional[models.StudentAttempt]:
    return db.query(models.StudentAttempt).filter(models.StudentAttempt.id == attempt_id).first()


def delete_attempt(db: Session, attempt: models.StudentAttempt) -> None:
    db.delete(attempt)
    db.commit()


def get_attempts_by_session(db: Session, session_id: int, *, with_progress: bool = False) -> List[models.StudentAttempt]:
    query = (
        db.query(models.StudentAttempt)
        .filter(models.StudentAttempt.session_id == session_id)
        .order_by(models.StudentAttempt.started_at)
    )
    if with_progress:
        query = query.options(selectinload(models.StudentAttempt.answers).load_only(
            models.StudentAnswer.question_id, models.StudentAnswer.is_correct
        ).joinedload(models.StudentAnswer.question).load_only(models.Question.id, models.Question.order_index))
    return query.all()


def get_all_finished_attempts(db: Session, teacher_id: int, is_archived: bool = False) -> List[models.StudentAttempt]:
    return (
        db.query(models.StudentAttempt)
        .join(models.TestSession)
        .join(models.Test)
        .filter(
            models.Test.teacher_id == teacher_id,
            models.StudentAttempt.status.in_([
                models.AttemptStatus.finished,
                models.AttemptStatus.timeout,
                models.AttemptStatus.stopped,
            ]),
            models.StudentAttempt.is_archived == is_archived
        )
        .order_by(models.StudentAttempt.finished_at.desc())
        .all()
    )


def start_attempt(db: Session, attempt: models.StudentAttempt) -> models.StudentAttempt:
    attempt.status = models.AttemptStatus.in_progress
    attempt.started_at = stored_now()
    db.commit()
    db.refresh(attempt)
    return attempt


def finish_attempt(
    db: Session,
    attempt: models.StudentAttempt,
    score: float,
    max_score: float,
    status: models.AttemptStatus = models.AttemptStatus.finished,
) -> models.StudentAttempt:
    attempt.status = status
    attempt.finished_at = stored_now()
    attempt.score = score
    attempt.max_score = max_score
    db.commit()
    db.refresh(attempt)
    return attempt


# ---------------------------------------------------------------------------
# StudentAnswer CRUD
# ---------------------------------------------------------------------------

def get_answer_by_attempt_and_question(
    db: Session, attempt_id: int, question_id: int
) -> Optional[models.StudentAnswer]:
    return (
        db.query(models.StudentAnswer)
        .filter(
            models.StudentAnswer.attempt_id == attempt_id,
            models.StudentAnswer.question_id == question_id,
        )
        .first()
    )


def upsert_answer(
    db: Session,
    attempt_id: int,
    question_id: int,
    answer_text: Optional[str],
    selected_options_json: Optional[str],
) -> models.StudentAnswer:
    answer = get_answer_by_attempt_and_question(db, attempt_id, question_id)
    if answer:
        answer.answer_text = answer_text
        answer.selected_options_json = selected_options_json
        answer.answered_at = stored_now()
    else:
        answer = models.StudentAnswer(
            attempt_id=attempt_id,
            question_id=question_id,
            answer_text=answer_text,
            selected_options_json=selected_options_json,
        )
        db.add(answer)
    db.commit()
    db.refresh(answer)
    return answer


def get_answers_by_attempt(db: Session, attempt_id: int) -> List[models.StudentAnswer]:
    return (
        db.query(models.StudentAnswer)
        .filter(models.StudentAnswer.attempt_id == attempt_id)
        .all()
    )


def save_graded_answer(
    db: Session,
    answer: models.StudentAnswer,
    is_correct: bool,
    awarded_points: float,
) -> models.StudentAnswer:
    answer.is_correct = is_correct
    answer.awarded_points = awarded_points
    db.commit()
    db.refresh(answer)
    return answer


# ---------------------------------------------------------------------------
# EventLog CRUD
# ---------------------------------------------------------------------------

def create_event_log(
    db: Session,
    attempt_id: int,
    event_type: models.EventType,
    details: Optional[str] = None,
) -> models.EventLog:
    log = models.EventLog(
        attempt_id=attempt_id,
        event_type=event_type,
        details=details,
    )
    db.add(log)
    db.commit()
    db.refresh(log)
    return log


def get_event_logs_by_attempt(db: Session, attempt_id: int) -> List[models.EventLog]:
    return (
        db.query(models.EventLog)
        .filter(models.EventLog.attempt_id == attempt_id)
        .order_by(models.EventLog.event_time)
        .all()
    )
