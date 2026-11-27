# Карта проекта `SchedGen_PreRelease`

Репозиторий объединяет несколько подсистем вокруг одного цикла работы с расписанием:

1) **База расписания (SQLite)** — единственный источник данных: все занятия всех типов, колонки аудиторий, справочники, журнал изменений
2) **Редактор в браузере (gear_xls)** — Flask + JS: все роли правят базу одновременно, каждое изменение сохраняется сразу; руководители проектов бронируют помещения; интерфейс на русском и немецком
3) **Публикация** — HTML/PDF строятся визуализатором прямо из базы (кнопки GUI 4/7/8), без Excel и оптимизатора
4) **Оптимизация (OR-Tools / CP-SAT)** — контур предпочтений: экспорт базы → `newpref.xlsx` (*Plannung*) → оптимизатор → результат (*Schedule*) обратно в базу
5) **GUI-обвязка** — кнопки на сервере для публикации, Excel-контура и запуска оптимизатора

Ниже — что где лежит, точки входа и контракты данных.

---

## 1) Директории верхнего уровня

### `xlsx_initial/`
Excel-файлы оптимизатора.
- `xlsx_initial/schedule_planning.xlsx` — исходный вход оптимизации (лист `Plannung`)
- `xlsx_initial/newpref.xlsx` — вход из базы: строится кнопкой 7.0 (экспорт базы → макрос `Modul1.bas`)

### `gear_xls/`
База расписания, мультипользовательский Flask-сервер, страница редактора, публикация и обмен с Excel. Подробно — `gear_xls/ARCHITECTURE.md`.
- `gear_xls/storage/` — слой SQLite: соединение и прагмы (`db.py`), схема (`schema.py`), правила записи (`records.py`), транзакции и журнал (`repository.py`), миграция прежних файлов (`legacy_import.py`) и обратная выгрузка для отката (`legacy_export.py`), перенос записей в брони (`project_conversion.py`)
- `gear_xls/server_routes.py` — Flask-приложение: вход, `/schedule`, `/health`, язык сессии (`/api/ui-language`), проверка `Origin`; маршруты в Blueprint: `api_routes.py` (занятия, колонки, справочники, лента изменений), `backup_routes.py` (резервные копии), `schedule_admin_routes.py` (экспорт в Excel, «Новое расписание»), `rooms_routes.py` (отчёт аудиторий)
- `gear_xls/editor_page.py` — страница `/schedule` при каждом запросе: каркас из `generators/`, встроенные модули `html_javascript.py`, снимок данных и внешние скрипты `static/` с версиями по хешу (`asset_versions.py`)
- `gear_xls/static/` — клиент: `i18n.js` (тексты языка сессии), `schedule_store.js` (данные, версии, лента), `lesson_render.js` (единственный рендер блоков), `lesson_gestures.js` (перетаскивание и ресайз), `lesson_edit.js` (диалоги, отказы 409/404, предупреждения о пересечениях), `auth_ui.js` (права, навигация, переключатель RU/DE), `project_ui.js` (плашки и диалоги броней, карточка по правому клику), `rooms_booking.js` (брони на «Аудиториях», «Забронировать»), `backup_ui.js`, `rooms_report.js`, поиск
- `gear_xls/js_modules/` — встроенные модули страницы (сетка, позиционирование, колонки, меню, диалоги)
- `gear_xls/lesson_rules.py`, `schedule_conflicts.py` — правила записей и проверка пересечений (правило оптимизатора `rental_conflicts.fixed_conflict_type`)
- `gear_xls/access.py`, `projects.py` — права сессии (типы, проекты, скрытие имён учеников) и список проектов из `config/projects.json`
- `gear_xls/i18n.py`, `gear_xls/i18n/*.json` — словарь текстов интерфейса редактора (ключ → `ru`, `de`); проверка — `tests/test_i18n.py`
- `gear_xls/publication.py` — публикация из базы (GUI 4/7/8, CLI `scripts/publish_from_db.py`)
- `gear_xls/excel_db_export.py`, `excel_db_import.py`, `group_replacement.py` — экспорт базы в Excel, загрузка результата оптимизации, «Новое расписание»
- `gear_xls/scripts/` — `migrate_to_sqlite.py` (dry-run / apply / export-legacy), `publish_from_db.py`, `set_password.py`, `convert_to_project.py` (plan / apply: перенос записей в брони проектов)
- `gear_xls/windows_runtime.py` — tray: запуск и остановка Flask на сервере
- `gear_xls/config/` — `users.json` (bcrypt; `projects` и `lang`), `projects.json` (ключ, название, цвет, подпись проекта), `secret_key.txt`, `server.json`
- `gear_xls/schedule_state/` — база `schedgen.sqlite3`; прежние `base_schedule.json`, `individual_lessons.json`, `lock.json` на сервере остаются архивом
- `gear_xls/backups/` — резервные копии базы (ZIP); `gear_xls/excel_exports/` — экспорты в Excel

**Роли пользователей** (`gear_xls/config/users.json`):
- `admin` — все типы, включая групповые и брони всех проектов; справочники; экспорт и загрузка Excel; «Новое расписание»; резервные копии и восстановление
- `editor` — individual, nachhilfe, trial и брони всех проектов; перевод trial в обычный тип; справочники
- `organizer` — только аренда (rental); справочники
- `manager` — брони всех проектов; остальное только просмотр, имена учеников видит
- `project_lead` — брони своих проектов (поле `projects`); в занятое помещение бронь не сохраняется (`ROOM_OCCUPIED`); имён учеников не видит
- `viewer` — только просмотр

Колонки добавляют все роли с правами правки; колонку удаляет роль, которая может удалить каждую запись в ней. Язык интерфейса по умолчанию — поле `lang` учётной записи (`ru` / `de`), переключатель RU/DE в шапке меняет его до выхода.

Глобальной блокировки нет: пользователь сам включает у себя режим редактирования, на других это не влияет.

### `visualiser/`
Визуализация расписания в PDF/HTML.
- Вход публикации: JSON-снимок базы `visualiser/schedule_snapshot.json` (`--input-json`)
- Прежний вход: `visualiser/optimized_schedule.xlsx` (лист `Schedule` с **англ.** колонками) — при нём строятся и PDF по преподавателям и группам
- Выход: `visualiser/enhanced_schedule_visualization.pdf` + `.html`; при `publication_html.two_files` в `config.json` вместо одного HTML — групповой (`…_groups.html`, его читают сайт и портал) и полный со всеми типами (`…_all.html`, брони цветом проекта, `visualiser/booking_html.py`). В PDF и на TV броней нет
- HTML для портала регистрации (`trial_intake` в `config.json`): каталог `trial-intake-catalog` и при `cta_enabled` ссылка на group-карточке — `/probestunde?lesson=<id>`; у плановых групп «Der Kurs befindet sich in der Planung…» — «Auf die Warteliste / В лист ожидания» на `/warteliste?lesson=<id>`, подпись без числового суффикса (`visualiser/planned_lessons.py`). Каталог и ID от этого не меняются, PDF тоже.
- Интерактивный слой HTML (`visualiser/public_schedule_ui.py`; `visualiser/public_ui/schedule_ui.js` и `.css` встраиваются в файл): DE/RU (переключатель; по умолчанию язык браузера, затем запомненный выбор), поиск по нескольким словам (каждое слово — начало слова карточки; понимает русские названия предметов), кнопки возраста (`visualiser/lesson_age.py`: `lessonAgeRange` портала плюс «3Jahrige»; `filter_age_ranges` ставит открытым диапазонам верхнюю границу — из предмета, по следующей группе «ab M» того же направления в тот же день, иначе N+4; «ab 16J» и старше и занятия без возраста — без границы; без возраста — любому ребёнку старше 3 лет), «Neue Gruppen» и свечение плановых карточек, ссылка на набор карточек `?lessons=<префиксы ID через запятую>` с кнопкой «Ganzen Stundenplan anzeigen», конструктор таких ссылок `?builder=1`, параметры `lang`, `q`, `age`, `new=1`. Статичная разметка карточек немецкая, как прежде: её сверяет локальный импорт портала. Тёмной темы и переключателя темы нет (решение владельца 20.11.2026).
- Укомплектованные группы: при генерации HTML экспортёр один раз читает публичный `GET /probestunde/catalog` портала (`visualiser/trial_intake_status.py`; таймаут 8 с, без перенаправлений) и по ключу портала «предмет + группа + день недели» ставит вместо кнопки «Diese Gruppe ist bereits belegt / Эта группа уже укомплектована». Без ответа портала кнопки остаются у всех групп (сообщение в логе публикации); каталог JSON не меняется. Отметка действует до следующей публикации.

### `visualiserTV/`
Почти тождественный `visualiser/`, но под телевизор (PDF с заданными размерами холста); вход — свой снимок `visualiserTV/schedule_snapshot.json`.

### `gui_services/`
Сервисные модули GUI (Tkinter): UI, файлы, процессы, лог; действия — `app_actions.py`, `publication_actions.py` (4/7/8), `preference_actions.py` (3 и 7.0).

### `dist/`
Скомпилированный артефакт `ScheduleGenerator.exe` (сборка PyInstaller; конфиги сборки в репозитории не найдены).

---

## 2) Основные точки входа

### GUI на сервере
- `gui.py` — кнопки:
  - 2 — оптимизация (`main_sch.py`), 2.1 — открыть результат;
  - 3 — загрузить результат оптимизации в базу; 3.1 / 3.2 — запустить сервер, открыть веб-приложение;
  - 4 — предпросмотр из базы (без копирования), 4.1 / 4.2 — открыть PDF / HTML (в режиме двух HTML — оба);
  - 7.0 — новые предпочтения из базы (`newpref.xlsx`); 7 — опубликовать из базы (проверка пересечений → визуализатор → OneDrive);
  - 8 — TV-визуализатор из базы.

### Веб-редактор
- `gear_xls/server_routes.py` — Flask-сервер (на сервере его запускает tray, `server_tray.py`; вручную — `python gear_xls/server_routes.py`)
- `start_flask.bat` — батник с захардкоженным путём сервера

### Оптимизация
- `main_sch.py` — CLI оптимизатора: `Plannung` через `reader.py` → модель `scheduler_base.py` → `visualiser/optimized_schedule.xlsx` через `output_utils.py`

### Публикация и обслуживание базы
- `gear_xls/scripts/publish_from_db.py publish|preview|tv [--lesson-type F]` — то же, что кнопки 7/4/8
- `gear_xls/scripts/migrate_to_sqlite.py dry-run|apply|export-legacy` — перенос прежних файлов в базу и обратно
- `gear_xls/scripts/convert_to_project.py plan|apply` — перенос записей других типов в брони проектов по утверждённому плану (при остановленном Flask, на локальной копии базы)

---

## 3) Контракты данных — самое важное

### 3.1 База `gear_xls/schedule_state/schedgen.sqlite3`
- `lessons` (схема v3): `id` (UUID), `lesson_type` (group / individual / nachhilfe / trial / rental / project), `building` (Villa / Kolibri), `day` (Mo–So), `room` (без префикса здания), `start_time` / `end_time` («HH:MM», хранятся точно), `subject`, `teacher`, `students` (у групповых — группа, у аренды — описание, у брони — участники), `color` (`#rrggbb`; у брони нет — цвет задаёт проект), `trial_dates` / `rental_dates` (ISO-даты своего типа; бронь — `rental_dates`), `project` и `comment` (только у брони), `metadata`, `version`
- Бронь проекта (`project`): ключ проекта из `config/projects.json`, еженедельно или по датам; разовые брони после последней даты удаляются автоматически, как пробные
- `room_columns` (явные колонки, в том числе пустые), `catalog_items` (бывшие `spiski/*.txt`), `change_log` (журнал; последний `seq` = `data_version`), `meta` (`epoch`, отметки очистки trial, публикации, автокопии, миграции)
- Каждое изменение — одна транзакция с проверкой версии записи и эпохи. Массовая замена (восстановление, загрузка результата оптимизации, «Новое расписание») поднимает эпоху.

### 3.2 Снимок публикации: `visualiser/schedule_snapshot.json`
`{format: "schedgen.publication_snapshot", version: 1, created_at, created_by, epoch, data_version, records: [...]}`; запись — `subject, group (= students), teacher, room, building, day, start_time, end_time, duration, lesson_type, trial_dates_json, rental_dates_json, block_id`, у брони ещё `project, project_name, project_label, project_color` (комментарий в снимок не попадает). Перезаписывается каждой публикацией; историю хранит журнал базы.

### 3.3 Выход оптимизатора: лист `Schedule` (табличный формат)
Файл по умолчанию: `visualiser/optimized_schedule.xlsx`, генерация `output_utils.export_to_excel()`.
Колонки (английские имена): `subject, group, teacher, room, building, day, start_time, end_time, duration, pause_before, pause_after`; листы `T_<teacher>`, `G_<group>`, `R_<room>`, скрытый `__schedule_sync` переносится из входа.

### 3.4 Экспорт базы в Excel: лист `Schedule` (A–K + L–P)
`gear_xls/excel_db_export.py` → `gear_xls/excel_exports/schedule_export_<время>.xlsx`:
- A–K с **русскими** заголовками («Занятие», «Группа», …, «Даты (JSON)»), служебные L–P: `block_id`, `rental_dates_json`, `source_layer`, `color`, `block_metadata_json`;
- скрытый `__schedule_sync`: `format_version 1`, `source_base_revision` / `source_individual_revision` = `db:<эпоха>:<seq последнего изменения групповых / управляемых>`, `snapshot_scope full`;
- бронь проекта выгружается строкой аренды (`rental`, её даты, ключ проекта в `block_metadata_json`): `Modul1` и оптимизатор держат её как фиксированную занятость помещения, кнопка 3 читает её обратно как бронь.

Читает `gear_xls/excel_parser.py` (по позиции колонок; понимает и выход оптимизатора). `visualiser/` ждёт **английские** имена, поэтому экспорт в визуализатор напрямую не подаётся.

### 3.5 Вход оптимизатора: лист `Plannung` (14-строчные секции)
Файл: `xlsx_initial/schedule_planning.xlsx` или `xlsx_initial/newpref.xlsx`; чтение `reader.py:ScheduleReader.read_excel()`.
- лист `Plannung` (поиск по `lower() == "plannung"`); каждая секция — 14 строк;
- колонки **B/C/D**: `B` — основное занятие, `C/D` — связанные (цепочка B→C→D); `reader.py` проставляет `linked_classes`, `previous_class`, `next_class`.

`newpref.xlsx` строит макрос `CreateSchedulePlanning` из `gear_xls/Modul1.bas` по экспорту базы (3.4); отметка `__schedule_sync` переносится в него и дальше в результат оптимизатора.

---

## 4) "Ядро оптимизатора" (модули в корне)

Ориентир по ответственности:
- `reader.py` — парсинг `Plannung` → `ScheduleClass` (+ построение связей B→C→D)
- `scheduler_base.py` — класс `ScheduleOptimizer`: слоты времени, сбор ресурсов, сборка модели, `solve()`
- `model_variables.py` — создание переменных CP-SAT (день/старт/кабинет), поддержка "временных окон"
- `constraints.py` — агрегатор ограничений (ре-экспорт)
  - `linked_constraints.py` — ограничения для связанных занятий (цепочки)
  - `resource_constraints.py` — конфликты ресурсов (teacher/room/group) + пред-проверки
  - `time_conflict_constraints.py` / `time_constraint_utils.py` — логика "не пересекаться по времени", спец-случаи для окон/фиксированных
- `objective.py` — целевая функция (перемещения/окна) + доп.веса из `timewindow_adapter.py`
- `timewindow_adapter.py` / `sequential_scheduling*.py` — эвристики/адаптеры под временные окна и последовательное размещение
- `output_utils.py` — экспорт решения в Excel
- `rental_conflicts.py` — общее правило попарного конфликта фиксированных занятий (оптимизатор, проверка публикации, сервер редактора)

Старые/параллельные визуализаторы (в корне):
- `schedule_visualizer.py` / `visualisation.py` — matplotlib-визуализации (историческое/вспомогательное)

---

## 5) Сквозной сценарий

1) **Повседневная работа**: администратор (групповые), редактор (индивидуальные, Nachhilfe, пробные), организатор (аренда), руководство и руководители проектов (брони помещений) одновременно правят расписание в браузере. Каждое изменение сразу записывается в базу и через несколько секунд видно остальным; пересечения подсвечиваются у всех.
2) **Публикация**: кнопка 7 на сервере — снимок базы → проверка пересечений (при любом пересечении отказ со списком) → визуализатор → PDF/HTML (при `publication_html` — групповой и полный HTML) → копия в OneDrive → отметка публикации (админ видит её в редакторе). Кнопка 4 — то же без копирования, кнопка 8 — TV.
3) **Контур предпочтений** (по необходимости): 7.0 — экспорт базы → `newpref.xlsx`; правка предпочтений в `Plannung`; 2 — оптимизатор → `optimized_schedule.xlsx`; 3 — загрузка групповых занятий в базу, если с экспорта групповые не менялись (иначе — новый экспорт). Индивидуальные, Nachhilfe, пробные и аренда всегда остаются из базы.
4) **Новый учебный год**: «Новое расписание» в меню админа (групповые удаляются, колонки по умолчанию) → результат оптимизации из `schedule_planning.xlsx` загружается кнопкой 3.
5) **Страховка**: ежедневная автокопия, копии перед каждой массовой заменой, ручные копии и восстановление из меню админа.

---

## 6) Конфиги и "технические" файлы

- `config.json` — копирование публикации (`copy_destination_path`, `auto_copy_enabled`), режим двух HTML (`publication_html`), учебный год, `trial_intake` (см. `README.md`)
- `config.example.json` — безопасный пример настроек без производственных путей
- `README.md` — установка, примеры и ограничения публичной версии
- `gear_xls/config/users.json` — учётные записи редактора (bcrypt-хэши, у руководителей проектов — `projects`, язык — `lang`); `gear_xls/scripts/set_password.py` — смена пароля
- `gear_xls/config/projects.json` — проекты для броней: `{"projects": [{key, name, color, label}]}`; правка действует без перезапуска
- `gear_xls/config/server.json` — адрес и порт Flask
- `logs/flask_server.log` — лог Flask (ротация в полночь, 30 дней)
