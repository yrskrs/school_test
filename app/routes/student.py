from starlette.concurrency import run_in_threadpool
from anyio import from_thread
from app.time_utils import timestamp_iso, format_kyiv
import json
import math
from datetime import datetime
from app.time_utils import stored_now, aware
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app import crud, models
from app.database import get_db
from app.deps import get_owned_attempt
from app.security import get_student_attempt_id, set_student_cookie
from app.services import event_log_service, result_service, session_service, test_service
from app.services import attempt_progress
from app.templating import templates
from app.services.testing_policy import (
    MAX_VIOLATIONS, VIOLATION_STOP_PREFIX, TERMINAL_STATUSES,
    has_attempt_capacity, lock_attempt, lock_session, stop_reason, student_attempts, violation_count,
)

router = APIRouter()


def _has_roster(roster_data):
    return bool(roster_data and (roster_data.get('available') or roster_data.get('required') or roster_data.get('students')))


def _schedule_info(session: Optional[models.TestSession]) -> dict:
    if not session or not session.scheduled_start_at:
        return {
            'locked': False,
            'scheduled_start_iso': None,
            'server_now_iso': None,
            'scheduled_start_display': None,
            'starts_in_seconds': 0,
        }
    now = stored_now()
    locked = now < session.scheduled_start_at
    remaining = max(0, math.ceil((aware(session.scheduled_start_at) - aware(now)).total_seconds())) if locked else 0
    return {
        'locked': locked,
        'scheduled_start_iso': timestamp_iso(session.scheduled_start_at),
        'server_now_iso': timestamp_iso(now),
        'scheduled_start_display': format_kyiv(session.scheduled_start_at, '%d.%m.%Y о %H:%M'),
        'starts_in_seconds': remaining,
    }


# ---------------------------------------------------------------------------
# Root — redirect to student login
# ---------------------------------------------------------------------------

@router.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def root(request: Request, db: Session = Depends(get_db)):
    if crud.count_teachers(db) == 0:
        return RedirectResponse(url="/setup", status_code=303)
    return RedirectResponse(url="/student/login")


# ---------------------------------------------------------------------------
# Student login
# ---------------------------------------------------------------------------

@router.get("/student/login", response_class=HTMLResponse)
async def student_login_page(
    request: Request,
    code: Optional[str] = None,
    manual: bool = False,
    db: Session = Depends(get_db),
):
    if crud.count_teachers(db) == 0:
        return RedirectResponse(url="/setup", status_code=303)
    target_session = None
    group_sessions = []
    shared_code = ""
    if code:
        code = code.strip().upper()
        target_session = session_service.find_active_session(db, code)
        if not target_session:
            group_sessions = session_service.find_active_sessions_by_shared_code(db, code)
            if group_sessions:
                shared_code = code
    if not code and not manual:
        # Шукаємо закріплену сесію (головну)
        target_session = db.query(models.TestSession).filter(
            models.TestSession.is_active == True,
            models.TestSession.is_pinned == True
        ).first()
        if target_session:
            code = target_session.access_code

    roster_data = None
    if target_session:
        from app.routes.integrations import get_session_roster_data
        roster_data = get_session_roster_data(db, target_session, enforce_schedule=True)
    elif group_sessions:
        from app.services.test_service import question_counts
        first = group_sessions[0]
        roster_data = {
            'title': first.test.title if first.test else '',
            'subject': first.display_subject_name or '',
            'class_name': '',
            'time_limit': first.test.time_limit_minutes if first.test else None,
            **question_counts(db, first.test),
            'students': [],
        }

    schedule_info = _schedule_info(target_session)
    has_roster = _has_roster(roster_data) and not schedule_info['locked']
    invalid_code = bool(code and not target_session and not group_sessions)
    error = (roster_data or {}).get('error') or ('Невірний код доступу або сесія завершена' if invalid_code else '')

    previous_id = get_student_attempt_id(request)
    previous = crud.get_attempt_by_id(db, previous_id) if previous_id else None
    return templates.TemplateResponse(
        request,
        "student_login.html", {
            "prefilled_code": code if (target_session or group_sessions) else "",
            "shared_code": shared_code,
            "group_sessions": group_sessions,
            "selected_class_code": "",
            "error": error,
            "roster_error": (roster_data or {}).get('error', ''),
            "session": target_session,
            "group_meta": group_sessions[0] if group_sessions else None,
            "auto_session": target_session,
            "question_counts": roster_data or {},
            "student_name": previous.student_name if previous else "",
            "roster_available": has_roster,
            "roster_students": roster_data['students'] if (roster_data and not schedule_info['locked']) else [],
            "roster_required": bool(roster_data and roster_data.get('required')) and not schedule_info['locked'],
            "allow_outside_class": bool(target_session and target_session.test.allow_outside_class),
            "other_student": False,
            "schedule_info": schedule_info,
        }
    )


@router.post("/student/login")
def student_login(
    request: Request,
    response: Response,
    student_name: str = Form(""),
    access_code: str = Form(...),
    selected_class_code: str = Form(""),
    shared_code: str = Form(""),
    roster_student_id: Optional[int] = Form(None),
    other_student: str = Form(''),
    db: Session = Depends(get_db),
):
    student_name = student_name.strip()
    access_code = access_code.strip().upper()
    selected_class_code = selected_class_code.strip().upper()
    active_shared_code = shared_code.strip().upper()

    group_sessions = []
    session = None
    if selected_class_code:
        session = session_service.find_active_session(db, selected_class_code)
        if not active_shared_code and access_code:
            active_shared_code = access_code
        if active_shared_code:
            group_sessions = session_service.find_active_sessions_by_shared_code(db, active_shared_code)
            if session and group_sessions and session.shared_code != active_shared_code:
                session = None
    else:
        session = session_service.find_active_session(db, access_code)
        if not session:
            group_sessions = session_service.find_active_sessions_by_shared_code(db, access_code)
            if group_sessions:
                active_shared_code = access_code

    roster_data = None
    if session:
        from app.routes.integrations import get_session_roster_data
        roster_data = get_session_roster_data(db, session, enforce_schedule=True)
    elif group_sessions:
        from app.services.test_service import question_counts
        first = group_sessions[0]
        roster_data = {
            'title': first.test.title if first.test else '',
            'subject': first.display_subject_name or '',
            'class_name': '',
            'time_limit': first.test.time_limit_minutes if first.test else None,
            **question_counts(db, first.test),
            'students': [],
        }

    def render_login_error(error_msg: str, status_code: int = 400):
        schedule_info = _schedule_info(session)
        has_roster = _has_roster(roster_data) and not schedule_info['locked']
        allow_outside_class = bool(session and session.test.allow_outside_class)
        return templates.TemplateResponse(
            request,
            "student_login.html",
            {
                "error": error_msg,
                "student_name": student_name,
                "prefilled_code": active_shared_code or access_code,
                "shared_code": active_shared_code,
                "group_sessions": group_sessions,
                "selected_class_code": selected_class_code,
                "session": session,
                "group_meta": group_sessions[0] if group_sessions else None,
                "auto_session": session,
                "question_counts": roster_data or {},
                "roster_available": has_roster,
                "roster_students": roster_data['students'] if (roster_data and not schedule_info['locked']) else [],
                "roster_required": bool(roster_data and roster_data.get('required')) and not schedule_info['locked'],
                "allow_outside_class": allow_outside_class,
                "other_student": other_student == '1' and allow_outside_class,
                "roster_student_id": roster_student_id,
                "roster_error": (roster_data or {}).get('error', ''),
                "schedule_info": schedule_info,
            },
            status_code=status_code,
        )

    if group_sessions and not session:
        return render_login_error("Оберіть ваш клас зі списку", 400)

    if not session:
        return render_login_error("Невірний код доступу або сесія завершена")

    if session.is_scheduled_locked:
        return render_login_error(
            f"Тест ще не розпочався. Доступ відкриється {format_kyiv(session.scheduled_start_at, '%d.%m.%Y о %H:%M')}.",
            403,
        )

    if roster_data.get('error'):
        return render_login_error(roster_data['error'], 403)

    if _has_roster(roster_data) and not roster_student_id and not session.test.allow_outside_class:
        return render_login_error("Учитель не дозволив проходження поза списком класу. Оберіть себе зі списку.", 403)

    if not student_name and roster_student_id:
        pupil = db.get(models.RosterStudent, roster_student_id)
        if pupil:
            student_name = pupil.full_name()[:200]

    if not student_name or (len(student_name) > 200 and not roster_student_id):
        return render_login_error("Введіть ім'я та прізвище (до 200 символів)")

    if roster_student_id:
        if roster_student_id not in {row['id'] for row in roster_data['students']}:
            return render_login_error('Оберіть учня зі списку саме цього класу.')
        pupil = db.get(models.RosterStudent, roster_student_id)
        student_name = pupil.full_name()[:200]
    elif session.roster_class_id and other_student != '1':
        return render_login_error('Оберіть свій запис зі списку цього класу.')

    # Admission and counting share a transaction, including concurrent requests.
    lock_session(db, session)
    if not session.is_active:
        return render_login_error("Сесія завершена", 403)
    if _has_roster(roster_data) and not roster_student_id and not session.test.allow_outside_class:
        return render_login_error("Учитель не дозволив проходження поза списком класу. Оберіть себе зі списку.", 403)
    attempts = student_attempts(db, session.id, student_name, roster_student_id)
    existing = next((a for a in reversed(attempts) if a.status not in TERMINAL_STATUSES), None)

    if not existing and not has_attempt_capacity(session.test, attempts):
        return render_login_error("Ви використали всі дозволені проходження цього тесту.", 403)

    if existing:
        lock_attempt(db, existing)
        if get_student_attempt_id(request) != existing.id:
            state = dict(existing.progress_state or {})
            allow_transfer = state.get('allow_device_transfer', False)
            if existing.status not in (models.AttemptStatus.paused, models.AttemptStatus.not_started) and not allow_transfer:
                return render_login_error(
                    "Цей учень уже проходить тест на іншому пристрої або відкрив його в іншій вкладці. "
                    "Продовжте у тому самому браузері або попросіть учителя натиснути «Пауза» чи «Дозволити інший ПК» у моніторингу для входу з цього комп’ютера.",
                    409
                )
            import secrets
            if existing.status == models.AttemptStatus.not_started:
                existing.auth_nonce = secrets.token_urlsafe(32)
                state.pop('allow_device_transfer', None)
                existing.progress_state = state
                event_log_service.log_event(
                    db, existing.id, models.EventType.reconnect,
                    "Вхід до нерозпочатої спроби з нового пристрою/браузера"
                )
            else:
                checkpoint_state = attempt_progress.checkpoint(db, existing)
                checkpoint_state['previous_generation'] = checkpoint_state.get('generation', 0)
                checkpoint_state['generation'] = checkpoint_state.get('generation', 0) + 1
                checkpoint_state.pop('allow_device_transfer', None)
                existing.progress_state = checkpoint_state
                existing.auth_nonce = secrets.token_urlsafe(32)
                event_log_service.log_event(
                    db, existing.id, models.EventType.reconnect,
                    "Відновлення спроби в іншому браузері/пристрої"
                )
        db.commit()
        attempt = existing
    else:
        from app.services.outside_students import browser_identity
        outside_id, outside_cookies = browser_identity(request, session.test.teacher_id, student_name) if not roster_student_id else (None, {})
        attempt = crud.create_attempt(db, session_id=session.id, student_name=student_name, roster_student_id=roster_student_id, outside_student_id=outside_id)
        event_log_service.log_event(db, attempt.id, models.EventType.login, f"name={student_name}")
        try:
            from app.websocket_manager import ws_manager
            from_thread.run(ws_manager.broadcast, attempt.session_id, {
                "event": "login",
                "student_name": attempt.student_name,
                "attempt_id": attempt.id,
            })
        except Exception:
            pass

    redirect = RedirectResponse(url=f"/student/instruction/{attempt.id}", status_code=303)
    set_student_cookie(redirect, attempt.id)
    if not roster_student_id and not existing:
        from app.services.outside_students import remember
        remember(redirect, outside_cookies)
    return redirect


# ---------------------------------------------------------------------------
# Instruction page
# ---------------------------------------------------------------------------

@router.get("/student/instruction/{attempt_id}", response_class=HTMLResponse)
async def student_instruction(
    request: Request,
    attempt_id: int,
    db: Session = Depends(get_db),
    attempt: models.StudentAttempt = Depends(get_owned_attempt),
):

    if attempt.session.is_scheduled_locked:
        return RedirectResponse(url=f"/student/login?code={attempt.session.access_code}", status_code=303)

    if attempt.status in (models.AttemptStatus.finished, models.AttemptStatus.timeout, models.AttemptStatus.stopped):
        return RedirectResponse(url=f"/student/test/{attempt_id}/finished")

    test = attempt.session.test
    
    # Calculate actual question count
    existing_answers_count = db.query(models.StudentAnswer).filter_by(attempt_id=attempt.id).count()
    if existing_answers_count > 0:
        question_count = existing_answers_count
    else:
        question_count = test_service.question_counts(db, test)['assigned_question_count']

    return templates.TemplateResponse(
        request,
        "student_instruction.html", {
        "attempt": attempt,
        "test": test,
        "question_count": question_count,
    })


# ---------------------------------------------------------------------------
# Take test
# ---------------------------------------------------------------------------

@router.get("/student/test/{attempt_id}", response_class=HTMLResponse)
async def take_test(
    request: Request,
    attempt_id: int,
    db: Session = Depends(get_db),
    attempt: models.StudentAttempt = Depends(get_owned_attempt),
):

    if attempt.session.is_scheduled_locked:
        return RedirectResponse(url=f"/student/login?code={attempt.session.access_code}", status_code=303)

    is_new_start = False
    if attempt.status == models.AttemptStatus.not_started:
        attempt = crud.start_attempt(db, attempt)
        event_log_service.log_event(db, attempt.id, models.EventType.start_test)
        is_new_start = True

    if attempt.session.is_scheduled_locked:
        return RedirectResponse(url=f"/student/login?code={attempt.session.access_code}", status_code=303)

    if attempt.status in (models.AttemptStatus.finished, models.AttemptStatus.timeout, models.AttemptStatus.stopped):
        return RedirectResponse(url=f"/student/test/{attempt_id}/finished")

    test = attempt.session.test
    test_payload = test_service.build_test_payload(db, attempt, shuffle=True)

    if is_new_start:
        try:
            from app.websocket_manager import ws_manager
            sorted_answers = sorted(attempt.answers, key=lambda a: a.question.order_index if a.question else 0)
            assigned_questions = [
                {"question_id": ans.question_id, "is_correct": ans.is_correct}
                for ans in sorted_answers
            ]
            await ws_manager.broadcast(attempt.session_id, {
                "event": "start_test",
                "student_name": attempt.student_name,
                "attempt_id": attempt.id,
                "assigned_questions": assigned_questions,
            })
        except Exception:
            pass

    # Підтягуємо збережені відповіді
    existing_answers = crud.get_answers_by_attempt(db, attempt_id)
    saved_answers = {}
    locked_question_ids = []  # питання, на які вже є реальна відповідь
    for ans in existing_answers:
        if ans.selected_options_json:
            saved_answers[ans.question_id] = json.loads(ans.selected_options_json)
            locked_question_ids.append(ans.question_id)
        elif ans.answer_text is not None:
            saved_answers[ans.question_id] = ans.answer_text
            # Порожній текст ("") — означає закінчився час, теж блокуємо
            locked_question_ids.append(ans.question_id)

    # Отримуємо раніше пропущені питання, які досі не мають відповідей
    skipped_event_logs = db.query(models.EventLog).filter(
        models.EventLog.attempt_id == attempt_id,
        models.EventLog.event_type == models.EventType.question_skipped
    ).all()
    skipped_question_ids = []
    for log in skipped_event_logs:
        if log.details and log.details.startswith("question_id="):
            try:
                qid = int(log.details.split("=", 1)[1].split()[0])
                if qid not in saved_answers and qid not in skipped_question_ids:
                    skipped_question_ids.append(qid)
            except ValueError:
                pass

    progress = attempt_progress.checkpoint(db, attempt)
    if 'skipped_questions' in progress:
        skipped_question_ids = [qid for qid in progress['skipped_questions'] if qid not in saved_answers]

    return templates.TemplateResponse(
        request,
        "take_test.html", {
        "attempt": attempt,
        "test": test,
        "test_payload": test_payload,
        "saved_answers": saved_answers,
        "locked_question_ids": locked_question_ids,
        "skipped_question_ids": skipped_question_ids,
        "time_remaining_seconds": progress['time_left'],
        "progress_state": progress,
        "session_id": attempt.session_id,
        "violation_count": db.query(models.EventLog).filter_by(
            attempt_id=attempt.id, event_type=models.EventType.tab_blur
        ).count(),
    })


# Portable draft/position checkpoint, separate from immutable graded answers.
@router.post("/student/test/{attempt_id}/progress")
async def save_progress(
    attempt_id: int,
    request: Request,
    db: Session = Depends(get_db),
    attempt: models.StudentAttempt = Depends(get_owned_attempt),
):
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(422, 'Невірний JSON прогресу')
    await run_in_threadpool(lock_attempt, db, attempt)
    # The cookie may have been replaced while this request waited for the lock.
    if get_student_attempt_id(request) != attempt.id:
        raise HTTPException(401, 'Спробу відкрито в іншому браузері')
    if attempt.status not in (models.AttemptStatus.in_progress, models.AttemptStatus.paused):
        raise HTTPException(409, 'Тест завершено')
    attempt.progress_state = attempt_progress.validate_checkpoint(db, attempt, body)
    db.commit()
    return {'status': 'ok'}


# ---------------------------------------------------------------------------
# Save answer (AJAX)
# ---------------------------------------------------------------------------

@router.post("/student/test/{attempt_id}/save-answer")
async def save_answer(
    attempt_id: int,
    request: Request,
    db: Session = Depends(get_db),
    attempt: models.StudentAttempt = Depends(get_owned_attempt),
):
    from app.services.answer_service import same_submission, validate_submission
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=422, detail="Невірний JSON відповіді")
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="Відповідь має бути об'єктом")
    question_id = body.get("question_id")
    if type(question_id) is not int or question_id <= 0:
        raise HTTPException(status_code=400, detail="question_id є обов'язковим")
    await run_in_threadpool(lock_attempt, db, attempt)
    existing_answer = crud.get_answer_by_attempt_and_question(db, attempt_id, question_id)
    if not existing_answer or existing_answer.question.test_id != attempt.session.test_id:
        raise HTTPException(status_code=404, detail="Питання не призначене цій спробі")
    answer_text, selected_json = validate_submission(existing_answer.question, body)
    if existing_answer and (
        existing_answer.selected_options_json is not None
        or existing_answer.answer_text is not None
    ):
        if same_submission(existing_answer, answer_text, selected_json):
            return {"status": "already_saved"}
        raise HTTPException(status_code=409, detail="Відповідь вже збережена і не може бути змінена")
    if attempt.status != models.AttemptStatus.in_progress:
        raise HTTPException(status_code=409, detail="Тест призупинено або завершено")

    is_correct, awarded = result_service.grade_answer(existing_answer.question, answer_text, selected_json)
    existing_answer.answer_text = answer_text
    existing_answer.selected_options_json = selected_json
    existing_answer.answered_at = stored_now()
    existing_answer.is_correct = is_correct
    existing_answer.awarded_points = awarded
    db.commit()

    event_log_service.log_event(
        db, attempt.id, models.EventType.answer_saved,
        f"question_id={question_id}"
    )

    # Broadcast через WebSocket
    from app.websocket_manager import ws_manager
    await ws_manager.broadcast(attempt.session_id, {
        "event": "answer_saved",
        "student_name": attempt.student_name,
        "attempt_id": attempt_id,
        "question_id": question_id,
        "is_correct": is_correct,
    })

    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Finish test
# ---------------------------------------------------------------------------

@router.post("/student/test/{attempt_id}/finish")
async def finish_test(
    attempt_id: int,
    request: Request,
    db: Session = Depends(get_db),
    attempt: models.StudentAttempt = Depends(get_owned_attempt),
):

    body = {}
    try:
        body = await request.json()
    except Exception:
        pass

    if not isinstance(body, dict) or type(body.get("timeout", False)) is not bool:
        raise HTTPException(422, "Невірний формат завершення тесту")
    is_timeout = body.get("timeout", False)
    await run_in_threadpool(lock_attempt, db, attempt)
    if attempt.status in (models.AttemptStatus.finished, models.AttemptStatus.timeout, models.AttemptStatus.stopped):
        return {"status": "already_finished", "redirect": f"/student/test/{attempt_id}/finished"}

    score, max_score = result_service.grade_all_answers(db, attempt, commit=False)
    status = models.AttemptStatus.timeout if is_timeout else models.AttemptStatus.finished
    crud.finish_attempt(db, attempt, score=score, max_score=max_score, status=status)

    event_type = models.EventType.timeout_auto_submit if is_timeout else models.EventType.test_finished
    event_log_service.log_event(db, attempt.id, event_type, f"score={score}/{max_score}")

    try:
        from app.services.result_export_service import generate_result_html
        from app.services.test_file_service import save_student_result_html
        html_content = generate_result_html(db, attempt)
        save_student_result_html(attempt.session.test, attempt, html_content)
    except Exception as e:
        print(f"Error saving HTML result: {e}")

    from app.websocket_manager import ws_manager
    await ws_manager.broadcast(attempt.session_id, {
        "event": "test_finished",
        "student_name": attempt.student_name,
        "attempt_id": attempt_id,
        "score": score,
        "max_score": max_score,
        "status": status.value,
        "finished_at": timestamp_iso(attempt.finished_at),
    })

    return {"status": "ok", "redirect": f"/student/test/{attempt_id}/finished"}


# ---------------------------------------------------------------------------
# Finished page
# ---------------------------------------------------------------------------

@router.get("/student/test/{attempt_id}/finished", response_class=HTMLResponse)
async def test_finished_page(
    request: Request,
    attempt_id: int,
    db: Session = Depends(get_db),
    attempt: models.StudentAttempt = Depends(get_owned_attempt),
):
    if attempt.status not in (models.AttemptStatus.finished, models.AttemptStatus.timeout, models.AttemptStatus.stopped):
        return RedirectResponse(f"/student/test/{attempt_id}", status_code=303)
    test = attempt.session.test
    answers = crud.get_answers_by_attempt(db, attempt_id)
    answers = sorted(answers, key=lambda a: a.question.order_index if a.question else 0)
    answers_map = {a.question_id: a for a in answers}

    percent = 0
    if attempt.max_score and attempt.max_score > 0:
        percent = round(attempt.score / attempt.max_score * 100, 1)

    attempts = student_attempts(db, attempt.session_id, attempt.student_name, attempt.roster_student_id)
    outside_allowed = True
    if attempt.roster_student_id is None and not test.allow_outside_class:
        from app.routes.integrations import get_session_roster_data
        outside_allowed = not _has_roster(get_session_roster_data(db, attempt.session))
    can_retake = (attempt.session.is_active and outside_allowed and has_attempt_capacity(test, attempts)
                  and all(a.status in TERMINAL_STATUSES for a in attempts))

    return templates.TemplateResponse(
        request,
        "test_finished.html", {
        "attempt": attempt,
        "test": test,
        "answers": answers,
        "answers_map": answers_map,
        "confirmed_question_ids": [a.question_id for a in answers if a.answer_text is not None or a.selected_options_json is not None],
        "percent": percent,
        "stop_reason": stop_reason(db, attempt_id),
        "can_retake": can_retake,
        "attempts_used": len(attempts),
    })


# ---------------------------------------------------------------------------
# Log browser event (AJAX)
# ---------------------------------------------------------------------------

@router.post("/student/event/{attempt_id}")
async def log_browser_event(
    attempt_id: int,
    request: Request,
    db: Session = Depends(get_db),
    attempt: models.StudentAttempt = Depends(get_owned_attempt),
):
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(422, "Невірний JSON події")
    if not isinstance(body, dict):
        raise HTTPException(422, "Невірний формат події")
    event_type_str = body.get("event_type", "")

    try:
        event_type = models.EventType(event_type_str)
    except ValueError:
        return {"status": "unknown_event"}

    allowed = {models.EventType.tab_blur, models.EventType.tab_focus,
               models.EventType.connection_lost, models.EventType.reconnect,
               models.EventType.question_skipped, models.EventType.question_returned,
               models.EventType.question_changed}
    if event_type not in allowed:
        return {"status": "ignored"}
    details = body.get("details")
    if details is not None and (not isinstance(details, str) or len(details) > 2000):
        raise HTTPException(422, "Невірний опис події")
    client_event_id = body.get("client_event_id")
    suffix = ""
    if client_event_id:
        import re
        if not isinstance(client_event_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", client_event_id):
            raise HTTPException(422, "Невірний ідентифікатор події")
        suffix = f" [event:{client_event_id}]"
    stored_details = (details or "") + suffix

    # Serialize event insertion, retry detection and stopping for this attempt.
    # A no-op UPDATE also takes a write lock on SQLite (FOR UPDATE does not).
    await run_in_threadpool(lock_attempt, db, attempt)
    duplicate = bool(suffix and db.query(models.EventLog).filter(
        models.EventLog.attempt_id == attempt_id,
        models.EventLog.details.endswith(suffix, autoescape=True),
    ).first())
    terminal = attempt.status in (
        models.AttemptStatus.finished, models.AttemptStatus.timeout, models.AttemptStatus.stopped,
    )
    ignored = event_type == models.EventType.tab_blur and (terminal or attempt.status == models.AttemptStatus.not_started)
    if not duplicate and not ignored:
        db.add(models.EventLog(attempt_id=attempt_id, event_type=event_type, details=stored_details))
        db.flush()
    count = violation_count(db, attempt_id)
    stopped_now = not terminal and attempt.status != models.AttemptStatus.not_started and count >= MAX_VIOLATIONS
    if stopped_now:
        score, max_score = result_service.grade_all_answers(db, attempt, commit=False)
        attempt.status = models.AttemptStatus.stopped
        attempt.finished_at = stored_now()
        attempt.score, attempt.max_score = score, max_score
        db.add(models.EventLog(attempt_id=attempt_id, event_type=models.EventType.stop_test,
            details=f"{VIOLATION_STOP_PREFIX} Автоматична зупинка після {count} порушень; score={score}/{max_score}"))
    db.commit()

    from app.websocket_manager import ws_manager
    if not duplicate and not ignored:
        question_id = None
        if (details or "").startswith("question_id="):
            try:
                question_id = int(details.split("=", 1)[1].split(";", 1)[0])
            except ValueError:
                pass
        await ws_manager.broadcast(attempt.session_id, {
            "event": event_type.value, "student_name": attempt.student_name,
            "attempt_id": attempt_id, "question_id": question_id, "details": details,
            "violation_count": count if event_type == models.EventType.tab_blur else None,
        })
    if stopped_now:
        try:
            from app.services.result_export_service import generate_result_html
            from app.services.test_file_service import save_student_result_html
            save_student_result_html(attempt.session.test, attempt, generate_result_html(db, attempt))
        except Exception as exc:
            print(f"Error saving stopped HTML result: {exc}")
        await ws_manager.send_to_student(attempt_id, {"event": "stop", "reason": "violations"})
        await ws_manager.broadcast(attempt.session_id, {
            "event": "stop", "student_name": attempt.student_name, "attempt_id": attempt_id,
            "status": "stopped",
            "finished_at": timestamp_iso(attempt.finished_at), "reason": "violations", "violation_count": count,
            "details": "Автоматична зупинка після третього порушення",
            "score": attempt.score, "max_score": attempt.max_score,
        })
    return {"status": "already_saved" if duplicate else "ignored" if ignored else "ok",
            "attempt_status": attempt.status.value, "violation_count": count,
            "stop_reason": stop_reason(db, attempt_id) if attempt.status == models.AttemptStatus.stopped else None}


@router.post("/student/test/{attempt_id}/retake")
def retake_test(
    attempt_id: int,
    db: Session = Depends(get_db),
    attempt: models.StudentAttempt = Depends(get_owned_attempt),
):
    outside_has_roster = False
    if attempt.roster_student_id is None:
        from app.routes.integrations import get_session_roster_data
        outside_has_roster = _has_roster(get_session_roster_data(db, attempt.session))
    lock_session(db, attempt.session)
    if attempt.session.is_scheduled_locked:
        raise HTTPException(403, "Тест ще не розпочався")
    test = attempt.session.test
    attempts = student_attempts(db, attempt.session_id, attempt.student_name, attempt.roster_student_id)
    if not attempt.session.is_active or not has_attempt_capacity(test, attempts):
        raise HTTPException(403, "Повторне проходження недоступне")
    if outside_has_roster and not test.allow_outside_class:
        raise HTTPException(403, "Учитель не дозволив проходження поза списком класу")
    if any(a.status not in TERMINAL_STATUSES for a in attempts):
        raise HTTPException(409, "Спочатку завершіть поточну спробу")
    new_attempt = crud.create_attempt(db, attempt.session_id, attempt.student_name, roster_student_id=attempt.roster_student_id, outside_student_id=attempt.outside_student_id)
    event_log_service.log_event(db, new_attempt.id, models.EventType.login, "Повторне проходження")
    redirect = RedirectResponse(f"/student/instruction/{new_attempt.id}", status_code=303)
    set_student_cookie(redirect, new_attempt.id)
    return redirect
