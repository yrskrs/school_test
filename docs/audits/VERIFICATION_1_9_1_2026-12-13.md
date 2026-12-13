# Перевірка виправлень 1.9.1 (спільне посилання, QR, XSS, фільтри) — 2026-12-13

Реліз 1.9.1 виправляє дефекти, знайдені під час незалежної перевірки 1.9.0
([звіт](VERIFICATION_1_9_0_2026-12-13.md)). Нижче — що саме змінено, як це перевірено
локально (Windows, реальний браузер) і які артефакти збережені.

## 1. Виправлені дефекти

### 1.1 [P1] Спільне посилання не показувало вибір класу

**Файл:** `app/templates/student_login.html` (блок `{% block scripts %}`).

Причина: `is_group_mode`/`is_locked` оголошувалися через `{% set %}` у блоці контенту, а
Jinja не переносить такі змінні в інший блок. У скриптах рендерилося
`let isGroupMode = false;`, і `updateViewMode()` одразу ховав `#shared-class-group`.

Виправлення: значення обчислюються безпосередньо з контексту шаблону:

```jinja
let isGroupMode = {{ 'true' if (group_sessions | default([], true) | length) > 0 else 'false' }};
let isScheduledLocked = {{ 'true' if (schedule_info | default({}, true)).locked else 'false' }};
```

**Перевірено:** сторінка `GET /student/login?code=<shared>` у Edge показує список класів без
дій користувача; вибір `7-А` підвантажує «Авраменко Олена»; для запланованого `7-Б`
показується таймер; вхід створює спробу. Скріншот
`docs/audits/artifacts/verification_1_9_1_2026-12-13/shared_link_fixed.png`.

### 1.2 [P2] QR на сторінці моніторингу ламався на апострофах

**Файл:** `app/templates/monitor_session.html`.

Дані більше не вставляються в inline-JS. Кнопки мають `data-monitor-qr`,
`data-qr-title`, `data-qr-subtitle`, а обробник додається через `addEventListener` і читає
`dataset`. Це одночасно прибирає `SyntaxError` для назв на кшталт
`Контрольна: Ім'я та прізвище` і усуває вектор ін’єкції коду через назву.

**Перевірено:** у Edge кнопка QR відкриває модалку, SVG рендериться, назва з апострофом
відображається коректно. Скріншот
`docs/audits/artifacts/verification_1_9_1_2026-12-13/monitor_qr_apostrophe.png`.
Регресійний серверний тест перевіряє відсутність `onclick="openMonitorQr(` і наявність
`data-qr-title="...&#39;..."`.

### 1.3 [P2] Назви класів вставлялися у вікно посилань через `innerHTML`

**Файл:** `app/static/js/teacher-lists.js`.

`createLinkResultCard` і рядки списку спільних класів будують статичну розмітку без даних,
а всі серверні значення (назва класу, статус, код, заголовок, посилання моніторингу)
виставляються через `textContent`/`setAttribute`/`classList`.

**Перевірено:** у браузері підмінено відповідь `fetch` на документ із назвою класу
`<img src=x onerror=...>` і заголовком `<b>...</b>`: у вікні посилань немає елементів
`img`/`b`, `window.__xss` не встановлюється, текст показується буквально, QR рендериться.

### 1.4 [P3] Фільтр за класом у журналі та списках знову звужує вибірку в SQL

**Файли:** `app/services/class_labels.py` (`class_match_prefilter`,
`collect_teacher_classes`), `app/routes/teacher.py` (журнал та експорт),
`app/services/teacher_list_service.py` (списки тестів і сесій).

Попередній SQL-відбір (superset) виконується за рівністю назв (`roster_class.name`,
`session.class_name`, `test.class_name`) та за наявністю мультикласових даних, після чого
залишається точна перевірка атрибуції в Python. Це повертає звуження вибірки для типових
сесій і зберігає коректність для мультикласових тестів. Перелік класів для фільтра
будується запитами лише потрібних колонок замість завантаження всіх ORM-об’єктів.

**Перевірено:** тест `test_journal_class_filter_keeps_exact_attribution` (спроби `7-А` не
потрапляють у фільтр `7-Б` і навпаки, обидва класи є у списку), повний набір тестів і
ручна перевірка журналу.

### 1.5 [P4] Дрібні виправлення

- `app/services/startup_schema.py`: оновлені бази отримують індекс
  `ix_test_sessions_shared_code` (раніше він створювався лише на нових БД).
- `app/routes/teacher.py`: одиночний `POST /tests/{id}/start-session` відхиляє клас, якого
  немає в `test.target_classes` (як і пакетний endpoint).
- `app/templates/student_login.html`: опечатка «Перевірьте» → «Перевірте».

## 2. Локальна перевірка (Windows)

- Повний набір тестів: `Ran 244 tests`, `FAILED (errors=11)` — це ті самі 11 середовищних
  помилок, що й до змін (10 × `test_maintenance` без `bash`, 1 × `test_submission_time` без
  `time.tzset`), ідентично відтворюються на базовому коміті `a390bd2`.
- `tests/test_multiclass_launch.py`: **8/8 OK**, зокрема нові регресійні тести:
  - `test_shared_page_js_flags_come_from_template_context`;
  - `test_monitor_qr_markup_survives_quoted_titles`;
  - `test_journal_class_filter_keeps_exact_attribution`;
  - `test_single_start_session_rejects_class_outside_test`;
  - перевірка індексу `ix_test_sessions_shared_code` після двох upgrade-проходів.
- Браузерний E2E (Edge/CDP, одноразова БД, реальний сервер): **23/23** перевірок
  (вікно запуску, спільне/окремі посилання, QR, блокування, таймер, автозняття блокування,
  вибір класу в спільному посиланні) та **18/18** (обхід 14 сторінок учителя без помилок JS,
  мультикласові чекбокси, фільтр списку, QR монітора з апострофом).
- Додатково: 3/3 перевірки стійкості вікна посилань до ворожої розмітки; 2/2 — ручне
  введення спільного коду (запасний шлях) і вибір класу.

Артефакти: `docs/audits/artifacts/verification_1_9_1_2026-12-13/` —
`full_suite_summary.txt`, `browser_checks.json`, скріншоти `shared_link_fixed.png`,
`monitor_qr_apostrophe.png`, `launch_links_modal.png`, `student_countdown_locked.png`.
QR-генератор у 1.9.1 не змінювався; його незалежна перевірка — в артефактах 1.9.0
(`qr_verification.txt`, 9/9 декодувань `zxing-cpp`, версії 2–10).

## 3. Версія та метадані

`VERSION`, `app/version.py`, `Dockerfile`, `compose.yaml`, `CHANGELOG.md`, `RELEASES.json`
і README узгоджені на **1.9.1** (патч-реліз: лише виправлення, без нових можливостей).

Розгортання на робочому сервері та Linux/PostgreSQL-перевірки зафіксовані окремим
комітом після їх виконання.
