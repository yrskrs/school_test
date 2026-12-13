# Перевірка виправлень 1.9.1 (спільне посилання, QR, XSS, фільтри) — 2026-12-13

> **Уточнення:** SQL-префільтр класів, доданий у 1.9.1, викликав регресію списку сесій
> на PostgreSQL (`DISTINCT` над `json`). Її виправлено в **1.9.2** —
> див. [перевірку 1.9.2](VERIFICATION_1_9_2_2026-12-13.md).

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
`monitor_qr_apostrophe.png`, `launch_links_modal.png`, `student_countdown_locked.png`,
а також серверні `linux_suite.txt`, `postgres_runtime_check.txt`, `production_checks.json`
і `deployment.json`. QR-генератор у 1.9.1 не змінювався; його незалежна перевірка — в
артефактах 1.9.0 (`qr_verification.txt`, 9/9 декодувань `zxing-cpp`, версії 2–10).

## 3. Версія та метадані

`VERSION`, `app/version.py`, `Dockerfile`, `compose.yaml`, `CHANGELOG.md`, `RELEASES.json`
і README узгоджені на **1.9.1** (патч-реліз: лише виправлення, без нових можливостей).

## 4. Розгортання на робочому сервері (192.168.1.13)

Розгортання виконано штатним `scripts/update.sh` (git pull → резервна копія БД і файлів →
збірка образу → перевірка готовності → ротація образів), коміт **`7723fd5`**.

- Образ `schooltest5-app:1.9.1` (id `sha256:9e01c885...`, мітки
  `org.opencontainers.image.version=1.9.1`, `org.opencontainers.image.revision=7723fd5`).
- Контейнер `school_test-app-1` — `healthy`; `/api/version` → `1.9.1`; `X-App-Version: 1.9.1`
  на `/healthz`, `/api/version`, `/student/login`, `/teacher/login` і статичних файлах.
- Резервна копія: `/home/yrsadmin/school_test/backups/2026-12-13_16-27-01-ROIl2F`;
  тег відкату `schooltest-rollback:2026-12-13_16-27-01-ROIl2F`.
- Після ротації залишено 5 образів (`1.9.1`, `1.9.0`, `1.9.0-5a8f64a`, `1.8.9-3e8f98a`,
  `1.7.1-rebuild20261025`); зайвий `1.8.9-best-grade` видалено.
- Статичні файли й шаблони в контейнері побайтово збігаються з репозиторієм (перевірено
  `sha256sum` у контейнері та порівнянням з локальними файлами; `qr.js`, `teacher-lists.js`,
  `teacher.css` також збігаються через HTTP).
- У PostgreSQL 16 підтверджено індекс `ix_test_sessions_shared_code` (його створює оновлений
  `startup_schema`), колонки `tests.class_names` і `test_sessions.scheduled_start_at`.
- На момент розгортання в продакшн-БД **немає жодної сесії зі спільним кодом** (0 рядків), тому
  живий сценарій спільного посилання на реальних даних не створювався: сторінка з кодом
  перевірена регресійним тестом у складі образу, а сам образ — повним Linux-набором тестів.

## 5. Linux/PostgreSQL перевірки (недоступні на Windows)

Обидві перевірки виконано на робочому сервері з образом 1.9.1:

- **Повний набір тестів у Linux-контейнері** (`python -m unittest discover`):
  `Ran 244 tests in 83.5s` → **OK**. Це закриває те, що не запускалося на Windows:
  `test_submission_time` (`time.tzset`), `test_maintenance` (потрібен `bash`),
  `test_cloud_archive`, `test_cloud_graph`, `test_cloud_records`, `test_cloud_transports`,
  `test_migration`, `test_multiclass_launch`. Лог: `linux_suite.txt`.
- **Ізольований PostgreSQL 16** (`tests/compose.runtime.yaml`, окремий проєкт, tmpfs, без
  портів і продакшн-томів): перевірено драйвери `postgresql`, `psycopg`, `psycopg2`, оновлення
  застарілої схеми та повторний старт, HTTP-сценарії, міграцію з SQLite (збереження даних,
  FK, наступні ID, відмова при зайнятій цілі, відкат при невалідному FK):
  `PASS: Python 3.11 image, PostgreSQL drivers, HTTP testing flows and SQLite migration (1.9.1)`.
  Лог: `postgres_runtime_check.txt`.
- Ізольований стенд після перевірки зупинено й видалено (`down -v`); продакшн-БД не змінювалася.

## 6. Висновок

Усі дефекти, знайдені в 1.9.0, виправлені й перевірені локально та на розгорнутому сервері:

| Дефект 1.9.0 | Стан у 1.9.1 |
|---|---|
| Спільне посилання без вибору класу | ✅ виправлено; 23/23 браузерних перевірок, регресійний тест у наборі |
| QR монітора ламався на апострофах | ✅ виправлено; 18/18, скріншот модалки з назвою `Ім'я` |
| Назви класів через `innerHTML` | ✅ виправлено; 3/3 перевірки з ворожою розміткою |
| Фільтр класів вантажив усе в Python | ✅ SQL-префільтр + точна атрибуція; тест журналу |
| Немає індексу `shared_code` на оновлених БД | ✅ індекс створюється і присутній у продакшн-БД |
| Клас поза списком тесту в `start-session` | ✅ відхиляється, регресійний тест |
| Опечатка «Перевірьте» | ✅ виправлено |

Відкритих дефектів з переліку 1.9.0 не залишилося. Єдине зауваження експлуатації: спільне
посилання у продакшні ще не використовувалося (0 сесій), тому перший реальний запуск варто
супроводити швидкою перевіркою на сторінці учня.

