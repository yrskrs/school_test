"""Tests for multi-class test creation, per-class launch settings, scheduled start lock, shared link, and QR support."""
import datetime as dt
import json
from pathlib import Path
import sys
import unittest
from urllib.parse import urlencode

_ROOT = Path(__file__).resolve().parents[1]
_TESTS_DIR = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

import test_flows as fixtures
from sqlalchemy import create_engine, inspect, text
from app import crud, models
from app.services import session_service
from app.services.startup_schema import ensure_legacy_columns
from app.time_utils import kyiv_time, stored_from_kyiv, stored_now


class MultiClassLaunchTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.Flows.asyncSetUp
    asyncTearDown = fixtures.Flows.asyncTearDown

    def _seed_two_classes(self):
        c1 = models.RosterClass(name="7-А", grade_level=7, letter="А", active=True)
        c2 = models.RosterClass(name="7-Б", grade_level=7, letter="Б", active=True)
        self.db.add_all([c1, c2])
        self.db.flush()
        s1 = models.RosterStudent(class_id=c1.id, first_name="Олена", last_name="Авраменко", active=True)
        s2 = models.RosterStudent(class_id=c2.id, first_name="Тарас", last_name="Бойко", active=True)
        self.db.add_all([s1, s2])
        self.db.commit()
        return c1, c2, s1, s2

    async def test_create_and_edit_multi_class_uses_checkboxes_and_filters(self):
        self._seed_two_classes()
        status, create_html, _ = await fixtures.http("GET", "/teacher/tests/create", cookie=self.teacher_cookie)
        self.assertEqual(status, 200)
        self.assertIn('name="class_names"', create_html)
        self.assertNotIn('<select id="class_name"', create_html)

        payload = urlencode([
            ("title", "Спільна контрольна"),
            ("subject", "Алгебра"),
            ("class_names", "7-А"),
            ("class_names", "7-Б"),
            ("custom_class_names", "7-В"),
            ("questions_json", json.dumps([
                {
                    "question_text": "2+2=?",
                    "question_type": "single_choice",
                    "points": 1.0,
                    "order_index": 0,
                    "options": [
                        {"option_text": "4", "is_correct": True, "order_index": 0},
                        {"option_text": "5", "is_correct": False, "order_index": 1},
                    ],
                }
            ])),
        ]).encode()
        created = await fixtures.http("POST", "/teacher/tests/create", payload, cookie=self.teacher_cookie, form=True)
        self.assertEqual(created[0], 303, created[1])

        self.db.expire_all()
        test = self.db.query(models.Test).order_by(models.Test.id.desc()).first()
        self.assertEqual(test.target_classes, ["7-А", "7-Б", "7-В"])
        self.assertEqual(test.class_name, "7-А, 7-Б, 7-В")

        _, edit_html, _ = await fixtures.http("GET", f"/teacher/tests/{test.id}/edit", cookie=self.teacher_cookie)
        self.assertRegex(edit_html, r'name="class_names"\s+value="7-А"\s+checked')
        self.assertRegex(edit_html, r'name="class_names"\s+value="7-Б"\s+checked')
        self.assertRegex(edit_html, r'name="class_names"\s+value="7-В"\s+checked')

        _, list_html, _ = await fixtures.http("GET", "/teacher/tests?class_filter=7-%D0%91", cookie=self.teacher_cookie)
        self.assertIn("Спільна контрольна", list_html)
        self.assertIn('id="launch-config-modal"', list_html)
        self.assertIn('id="launch-links-modal"', list_html)
        self.assertIn('id="qr-zoom-modal"', list_html)

        edit_payload = urlencode([
            ("title", "Спільна контрольна (оновлено)"),
            ("class_names", "7-А"),
            ("class_names", "7-В"),
        ]).encode()
        edited = await fixtures.http("POST", f"/teacher/tests/{test.id}/edit", edit_payload, cookie=self.teacher_cookie, form=True)
        self.assertEqual(edited[0], 200, edited[1])
        self.db.refresh(test)
        self.assertEqual(test.target_classes, ["7-А", "7-В"])

    async def test_batch_launch_separate_links_and_scheduled_lock(self):
        c1, c2, s1, s2 = self._seed_two_classes()
        test = crud.create_test(self.db, self.owner.id, {
            "title": "Тест для двох класів",
            "class_name": "7-А, 7-Б",
            "class_names": ["7-А", "7-Б"],
            "questions": [{
                "question_type": "single_choice",
                "question_text": "Питання 1",
                "order_index": 0,
                "options": [
                    {"option_text": "Так", "is_correct": True, "order_index": 0},
                    {"option_text": "Ні", "is_correct": False, "order_index": 1},
                ],
            }],
        })

        future_kyiv = (kyiv_time(stored_now()) + dt.timedelta(minutes=45)).strftime("%Y-%m-%dT%H:%M")
        status, body, _ = await fixtures.http(
            "POST",
            f"/teacher/tests/{test.id}/start-sessions",
            {
                "link_mode": "separate",
                "classes": [
                    {"class_name": "7-А", "start_mode": "now", "lesson_date": "2026-12-13"},
                    {"class_name": "7-Б", "start_mode": "scheduled", "scheduled_start_at": future_kyiv, "lesson_date": "2026-12-14"},
                ],
            },
            cookie=self.teacher_cookie,
        )
        self.assertEqual(status, 200, body)
        data = json.loads(body)
        self.assertEqual(data["link_mode"], "separate")
        self.assertIsNone(data["shared_code"])
        self.assertEqual(len(data["sessions"]), 2)

        sess_a = crud.get_session_by_id(self.db, data["sessions"][0]["id"])
        sess_b = crud.get_session_by_id(self.db, data["sessions"][1]["id"])
        self.assertEqual(sess_a.roster_class_id, c1.id)
        self.assertEqual(sess_b.roster_class_id, c2.id)
        self.assertFalse(sess_a.is_scheduled_locked)
        self.assertTrue(sess_b.is_scheduled_locked)

        # Scheduled session blocks roster API, login page, and POST login before start time
        r_status, r_body, _ = await fixtures.http("GET", f"/api/session-roster?code={sess_b.access_code}")
        self.assertEqual(r_status, 200)
        r_data = json.loads(r_body)
        self.assertTrue(r_data["locked"])
        self.assertGreater(r_data["starts_in_seconds"], 0)
        self.assertEqual(r_data["students"], [])

        login_status, login_html, _ = await fixtures.http("GET", f"/student/login?code={sess_b.access_code}")
        self.assertEqual(login_status, 200)
        self.assertIn("Тест ще не розпочався", login_html)
        self.assertIn('id="scheduled-countdown-timer"', login_html)
        self.assertNotIn("Бойко Тарас", login_html)

        early_post = await fixtures.http("POST", "/student/login", {
            "access_code": sess_b.access_code,
            "roster_student_id": s2.id,
        }, form=True)
        self.assertEqual(early_post[0], 403)
        self.assertEqual(len(crud.get_attempts_by_session(self.db, sess_b.id)), 0)

        # Once scheduled time passes, student can enter
        sess_b.scheduled_start_at = stored_now() - dt.timedelta(minutes=1)
        self.db.commit()
        unlocked_status, unlocked_body, _ = await fixtures.http("GET", f"/api/session-roster?code={sess_b.access_code}")
        self.assertEqual(unlocked_status, 200)
        unlocked_data = json.loads(unlocked_body)
        self.assertFalse(unlocked_data["locked"])
        self.assertEqual([row["name"] for row in unlocked_data["students"]], ["Бойко Тарас"])

        ok_post = await fixtures.http("POST", "/student/login", {
            "access_code": sess_b.access_code,
            "roster_student_id": s2.id,
        }, form=True)
        self.assertEqual(ok_post[0], 303, ok_post[1])

    async def test_shared_single_link_lets_students_pick_class_and_switches_roster(self):
        c1, c2, s1, s2 = self._seed_two_classes()
        test = crud.create_test(self.db, self.owner.id, {
            "title": "Єдине посилання тест",
            "class_name": "7-А, 7-Б",
            "class_names": ["7-А", "7-Б"],
            "questions": [{
                "question_type": "single_choice",
                "question_text": "Питання 1",
                "order_index": 0,
                "options": [
                    {"option_text": "Так", "is_correct": True, "order_index": 0},
                    {"option_text": "Ні", "is_correct": False, "order_index": 1},
                ],
            }],
        })
        future_kyiv = (kyiv_time(stored_now()) + dt.timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M")
        status, body, _ = await fixtures.http(
            "POST",
            f"/teacher/tests/{test.id}/start-sessions",
            {
                "link_mode": "single",
                "classes": [
                    {"class_name": "7-А", "start_mode": "now"},
                    {"class_name": "7-Б", "start_mode": "scheduled", "scheduled_start_at": future_kyiv},
                ],
            },
            cookie=self.teacher_cookie,
        )
        self.assertEqual(status, 200, body)
        data = json.loads(body)
        shared_code = data["shared_code"]
        self.assertTrue(shared_code)
        self.assertEqual(data["link_mode"], "single")
        code_a = data["sessions"][0]["access_code"]
        code_b = data["sessions"][1]["access_code"]

        page_status, page_html, _ = await fixtures.http("GET", f"/student/login?code={shared_code}")
        self.assertEqual(page_status, 200)
        self.assertIn('id="shared_class_select"', page_html)
        self.assertIn("7-А", page_html)
        self.assertIn("7-Б", page_html)

        grp_status, grp_body, _ = await fixtures.http("GET", f"/api/session-roster?code={shared_code}")
        self.assertEqual(grp_status, 200)
        grp_data = json.loads(grp_body)
        self.assertTrue(grp_data["is_group"])
        self.assertEqual([c["class_name"] for c in grp_data["classes"]], ["7-А", "7-Б"])

        # Picking class 7-А returns 7-А students; picking 7-Б returns locked schedule
        _, a_body, _ = await fixtures.http("GET", f"/api/session-roster?code={code_a}")
        self.assertEqual([row["name"] for row in json.loads(a_body)["students"]], ["Авраменко Олена"])
        _, b_body, _ = await fixtures.http("GET", f"/api/session-roster?code={code_b}")
        self.assertTrue(json.loads(b_body)["locked"])

        # Submitting shared code without picking class fails with 400
        missing_cls = await fixtures.http("POST", "/student/login", {
            "access_code": shared_code,
        }, form=True)
        self.assertEqual(missing_cls[0], 400)

        # Submitting shared code with class 7-А logs student into 7-А session
        ok_login = await fixtures.http("POST", "/student/login", {
            "access_code": shared_code,
            "shared_code": shared_code,
            "selected_class_code": code_a,
            "roster_student_id": s1.id,
        }, form=True)
        self.assertEqual(ok_login[0], 303, ok_login[1])
        self.assertEqual(len(crud.get_attempts_by_session(self.db, data["sessions"][0]["id"])), 1)

        # Submitting shared code with locked class 7-Б is rejected with 403
        locked_login = await fixtures.http("POST", "/student/login", {
            "access_code": shared_code,
            "shared_code": shared_code,
            "selected_class_code": code_b,
            "roster_student_id": s2.id,
        }, form=True)
        self.assertEqual(locked_login[0], 403)

    async def test_qr_script_served_and_schema_upgrade_idempotent(self):
        status, js_body, _ = await fixtures.http("GET", "/static/js/qr.js")
        self.assertEqual(status, 200)
        self.assertIn("SchoolTestQR", js_body)

        mem = create_engine("sqlite:///:memory:")
        with mem.begin() as conn:
            conn.execute(text("CREATE TABLE teachers (id INTEGER PRIMARY KEY)"))
            conn.execute(text("CREATE TABLE tests (id INTEGER PRIMARY KEY)"))
            conn.execute(text("CREATE TABLE test_sessions (id INTEGER PRIMARY KEY)"))
            conn.execute(text("CREATE TABLE student_attempts (id INTEGER PRIMARY KEY)"))
        ensure_legacy_columns(mem)
        ensure_legacy_columns(mem)
        insp = inspect(mem)
        self.assertIn("class_names", {c["name"] for c in insp.get_columns("tests")})
        sess_cols = {c["name"] for c in insp.get_columns("test_sessions")}
        self.assertTrue({"class_name", "shared_code", "scheduled_start_at"}.issubset(sess_cols))
        # upgraded databases must receive the shared-code index that fresh ones get
        self.assertIn(
            "ix_test_sessions_shared_code",
            {index["name"] for index in insp.get_indexes("test_sessions")},
        )

    # ------------------------------------------------------------------
    # Regressions found during the independent 1.9.0 verification
    # ------------------------------------------------------------------

    def _make_test(self, title, classes):
        return crud.create_test(self.db, self.owner.id, {
            "title": title,
            "class_name": ", ".join(classes),
            "class_names": list(classes),
            "questions": [{
                "question_type": "single_choice",
                "question_text": "Питання 1",
                "order_index": 0,
                "options": [
                    {"option_text": "Так", "is_correct": True, "order_index": 0},
                    {"option_text": "Ні", "is_correct": False, "order_index": 1},
                ],
            }],
        })

    async def test_shared_page_js_flags_come_from_template_context(self):
        """A {% set %} in the content block is invisible in the scripts block."""
        self._seed_two_classes()
        test = self._make_test("Спільне посилання JS", ["7-А", "7-Б"])
        sessions, shared_code = session_service.start_launch_sessions(self.db, test, [
            {"class_name": "7-А"},
            {"class_name": "7-Б", "scheduled_start_at": stored_now() + dt.timedelta(hours=1)},
        ], link_mode="single")
        _, page, _ = await fixtures.http("GET", f"/student/login?code={shared_code}")
        self.assertIn("let isGroupMode = true;", page)
        self.assertIn("let isScheduledLocked = false;", page)

        locked = next(s for s in sessions if s.display_class_name == "7-Б")
        _, locked_page, _ = await fixtures.http("GET", f"/student/login?code={locked.access_code}")
        self.assertIn("let isScheduledLocked = true;", locked_page)

    async def test_monitor_qr_markup_survives_quoted_titles(self):
        self._seed_two_classes()
        test = self._make_test("Контрольна: Ім'я та прізвище", ["7-А"])
        sessions, _ = session_service.start_launch_sessions(self.db, test, [{"class_name": "7-А"}])
        status, page, _ = await fixtures.http(
            "GET", f"/teacher/sessions/{sessions[0].id}/monitor", cookie=self.teacher_cookie
        )
        self.assertEqual(status, 200)
        self.assertIn("data-monitor-qr=", page)
        self.assertNotIn('onclick="openMonitorQr(', page)
        self.assertIn("data-qr-title=\"Контрольна: Ім&#39;я та прізвище\"", page)

    async def test_journal_class_filter_keeps_exact_attribution(self):
        c1, c2 = self._seed_two_classes()[:2]
        test = self._make_test("Журнал фільтр", ["7-А", "7-Б"])
        sessions, _ = session_service.start_launch_sessions(
            self.db, test, [{"class_name": "7-А"}, {"class_name": "7-Б"}]
        )
        by_class = {s.display_class_name: s for s in sessions}
        for class_name, student_id, student_name in (
            ("7-А", 1, "Авраменко Олена"),
            ("7-Б", 2, "Бойко Тарас"),
        ):
            attempt = crud.create_attempt(
                self.db,
                session_id=by_class[class_name].id,
                student_name=student_name,
                roster_student_id=student_id,
            )
            attempt.status = models.AttemptStatus.finished
            attempt.score = 1
            self.db.commit()

        _, page_a, _ = await fixtures.http("GET", "/teacher/journal?class_name=7-%D0%90", cookie=self.teacher_cookie)
        _, page_b, _ = await fixtures.http("GET", "/teacher/journal?class_name=7-%D0%91", cookie=self.teacher_cookie)
        self.assertIn("Авраменко Олена", page_a)
        self.assertNotIn("Бойко Тарас", page_a)
        self.assertIn("Бойко Тарас", page_b)
        self.assertNotIn("Авраменко Олена", page_b)
        # the filter dropdown still offers both classes
        self.assertIn("7-А", page_a)
        self.assertIn("7-Б", page_a)

    async def test_single_start_session_rejects_class_outside_test(self):
        self._seed_two_classes()
        test = self._make_test("Один клас", ["7-А"])
        launched = await fixtures.http(
            "POST",
            f"/teacher/tests/{test.id}/start-session",
            {"class_name": "9-З"},
            cookie=self.teacher_cookie,
            form=True,
        )
        self.assertEqual(launched[0], 303)
        location = launched[2][b"location"].decode()
        self.assertIn("launch_error=", location)
        self.assertEqual(self.db.query(models.TestSession).filter_by(test_id=test.id).count(), 0)

    async def test_sessions_list_avoids_distinct_on_json_and_renders_multiclass(self):
        from sqlalchemy import event
        from app.database import engine
        from app.services import teacher_list_service

        self._seed_two_classes()
        test = self._make_test("Сесії для списку", ["7-А", "7-Б"])
        session_service.start_launch_sessions(
            self.db, test, [{"class_name": "7-А"}, {"class_name": "7-Б"}]
        )

        statements = []
        def track(*args):
            statements.append(args[2])

        event.listen(engine, "before_cursor_execute", track)
        try:
            for kind in ("sessions", "tests"):
                teacher_list_service.build_list(
                    self.db, self.owner.id, kind, page=1, per_page=20,
                    tab="active", search="", class_filter="", state="all",
                )
        finally:
            event.remove(engine, "before_cursor_execute", track)

        for sql in statements:
            upper = sql.upper()
            if "DISTINCT" in upper:
                self.assertNotIn("CLASS_NAMES", upper)

        status, html, _ = await fixtures.http("GET", "/teacher/sessions", cookie=self.teacher_cookie)
        self.assertEqual(status, 200)
        self.assertIn("Сесії для списку", html)
        self.assertIn("7-А", html)
        self.assertIn("7-Б", html)

        filtered_status, filtered_html, _ = await fixtures.http(
            "GET", "/teacher/sessions?class_filter=7-%D0%91", cookie=self.teacher_cookie
        )
        self.assertEqual(filtered_status, 200)
        self.assertIn("Сесії для списку", filtered_html)


if __name__ == "__main__":
    unittest.main()
