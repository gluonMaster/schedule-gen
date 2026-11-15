# gear_xls — schedule database, browser editor and Excel exchange

## Purpose

All schedule data lives in one SQLite database. Several users edit it in the browser at the
same time, each within the rights of their role; every change is saved at once and reaches the
other pages through a change feed. There is no global edit lock and no draft of group lessons.
The published HTML/PDF is built from the database by the desktop app (GUI buttons 4/7/8).
Excel is a tool, not a link of the chain: export of the database and the loop of preferences
(export → Modul1 → `newpref.xlsx` → optimizer → result loaded back into the database).

## Data

**Database** `gear_xls/schedule_state/schedgen.sqlite3` (path via `runtime_paths.get_database_path`,
honours `SCHEDGEN_PROJECT_ROOT`). Standard `sqlite3`, no ORM; WAL, `foreign_keys=ON`,
`busy_timeout` 5 s, `synchronous=FULL`. A connection per request or operation; writes are short
`BEGIN IMMEDIATE` transactions. Schema version in `PRAGMA user_version` (currently 3), applied on open:
v3 rebuilds `lessons` with the columns `project` and `comment` and the new CHECKs, rows keep their order.

| Table | Content |
|---|---|
| `lessons` | every lesson of every type: `id` (UUID, group lessons too), `lesson_type` (group, individual, nachhilfe, trial, rental, project), `building`, `day`, `room` (normalized, no building prefix), `start_time`/`end_time` ("HH:MM", stored exactly), `subject`, `teacher`, `students`, `color` (`#rrggbb`; none for a booking), `trial_dates`/`rental_dates` (only of their type; a booking uses `rental_dates`), `project` and `comment` (bookings only), `metadata` (JSON), `version` |
| `room_columns` | explicit room columns (`building`, `day`, `room`), empty ones included |
| `catalog_items` | former `spiski/*.txt`: subjects, groups, teachers, rooms_Villa, rooms_Kolibri; unique ignoring case |
| `change_log` | journal: `seq` (its last value is `data_version`), time, author (login or `system`), action, entity, id, lesson type, state before/after |
| `meta` | `epoch`, `migration`, `last_trial_cleanup_at`, `last_publication`, `last_auto_backup` |

Derived values (`start_row`, `row_span`, `col_index`, `duration`, `room_display`) are not stored.
The **epoch** grows with a bulk replacement (restore, optimizer result, "Новое расписание",
migration); a client with an older epoch reloads everything.

Rules of the records (days, rental/trial dates, time, colour, role types) are in `lesson_rules.py`
and `storage/records.py`, one copy for the API, the migration, restore and the Excel import.

**Files that stay files:** `config/users.json` (accounts, bcrypt; optional `projects` and `lang`),
`config/projects.json` (projects, see below), `config/secret_key.txt`, `config/server.json`
(host/port), project `config.json` (OneDrive copy, `trial_intake`, `publication_html`).
The former `schedule_state/base_schedule.json`, `individual_lessons.json`, `lock.json` and
`html_output/schedule.html` are read only by the migration and stay on the server as an archive.

## Roles

| Role | May |
|---|---|
| `admin` | all types including group and the bookings of every project; trial → regular (not on So); catalogs; Excel export and loading the optimizer result; "Новое расписание"; backups and restore |
| `editor` | individual, nachhilfe, trial and the bookings of every project; trial → individual/nachhilfe (not on So); catalogs |
| `organizer` | rental only; catalogs |
| `manager` | the bookings of every project; sees everything else, pupils' names included |
| `project_lead` | the bookings of the projects in its `projects` field only; may not save into an occupied room; does not see pupils' names |
| `viewer` | view only |

`lesson_rules.ROLE_ALLOWED_TYPES` maps a role to its types; `access.for_user` adds the projects
(`ALL_PROJECTS_ROLES`: admin, editor, manager). The server checks the record before and after a
change in the same transaction (`allowed` = the `Access` of the session). Every role with rights
adds columns; a column is deleted only if the role may delete every record in it. Catalogs
(`/api/spiski/add`) are for `CATALOG_ROLES` (admin, editor, organizer). Rental and project
bookings never change their type; group never becomes a managed type or back. The rooms report is
open to every logged-in user. Publication runs only from the GUI on the server.

## Project bookings

A booking of a room by a project: `lesson_type = project`, `project` = a key of
`config/projects.json`, optional `comment` (≤ 1000 chars), weekly or on dates (`rental_dates`, the
rules of rental: on Sunday only on dates). `subject` is the title (the project's name by default),
`teacher` the person responsible, `students` the participants.
- **`projects.json`** — `{"projects": [{key, name, color, label?}]}`; key `[a-z0-9-]`, color
  `#rrggbb`, `label` (short tag on the block) defaults to `name`. Read by `projects.py`, cached by
  mtime: an edit works without a restart. A format error → no projects and a warning in the log.
  The page gets `window.SCHEDGEN_PROJECTS` and `window.SCHEDGEN_ACCESS = {role, types, projects,
  can_edit, hide_students}` (`access.page_globals`).
- **`ROOM_OCCUPIED`** (409, `STRICT_BOOKING_ROLES` = project_lead): a create or change that would add
  an overlap of the room with a record it did not overlap before is refused inside the write
  transaction, with the occupying records in `conflicts`. Other roles save with the usual warning.
- **Hidden names** (`HIDE_STUDENTS_ROLES` = project_lead): `students` of individual, nachhilfe and
  trial become `""` with `students_hidden: true`, the `groups` catalog is empty — in the page
  snapshot, `/api/schedule`, `/api/changes`, `current` of refusals and `/api/rooms/availability`
  (`access.view_*`, at the edge of the answer).
- **Dated bookings** whose dates have all passed are removed with the expired trials (author
  `system`); weekly ones stay.
- **Client:** `static/project_ui.js` — block style (light fill, project-coloured stripe and tag,
  comment mark), dialog parts of a booking, the card on right click for blocks of every type;
  `static/rooms_booking.js` — booking slots on "Аудитории" and the "Забронировать" button that opens
  a filled create dialog for a free window.
- **Conversion** `scripts/convert_to_project.py plan|apply` (`storage/project_conversion.py`):
  records of other types whose texts name a project are listed by `plan`; `apply` turns the
  approved ones into bookings in one transaction (id, time, texts and metadata kept, trial and
  rental dates kept, journal author `migration`). Refuses a network path or an open database.

## Parallel editing

- Each change is one request and one transaction: role rights, `expected_version` and epoch,
  validation, write with `version + 1`, one journal row.
- A stale version → 409 `VERSION_CONFLICT` with the current record and who changed it and when;
  a deleted record → 404 with who deleted it. Nothing is merged automatically; overwriting needs
  an explicit second action of the user ("Сохранить поверх"). Network errors are not retried.
- Pages poll `GET /api/changes` every 5 s (30 s on a hidden tab) and apply foreign changes one by
  one. A record the user is dragging, resizing or has open in a dialog waits until the action ends.
- Presence ("Сейчас в редакторе: …") is kept in memory of the Flask process (45 s window). The
  tray asks `/health.active_users` before stopping the server.
- Conflicts (room, teacher, group of overlapping lessons) are computed by the server with the
  optimizer's rule `rental_conflicts.fixed_conflict_type` (`schedule_conflicts.py`). Saving with a
  conflict succeeds with a warning to the author; every page highlights it; publication is refused.
- Expired trial lessons and dated project bookings are removed by a separate transaction (author
  `system`) at most every 5 minutes from the feed, and always before export and publication.

## HTTP routes

| Route | Who | Module |
|---|---|---|
| `GET/POST /login`, `POST /logout`, `GET /schedule`, `GET /health`, `POST /api/ui-language` | — / logged in | `server_routes.py` |
| `GET /api/schedule` → `{epoch, data_version, lessons, columns, conflicts, catalog, server_date, last_publication}` | logged in | `api_routes.py` |
| `GET /api/changes?since=&epoch=[&editing=1]` → changes, `deleted_ids`, `deleted_columns`, `conflicts`, `presence`, `reload_required` | logged in | `api_routes.py` |
| `POST /api/lessons`, `PATCH/DELETE /api/lessons/<id>`, `POST /api/lessons/<id>/convert` | by type and project of the role | `api_routes.py` |
| `POST/DELETE /api/columns` | every role with rights | `api_routes.py` |
| `POST /api/spiski/add` | admin/editor/organizer | `api_routes.py` |
| `GET/POST /api/backups`, `POST /api/backups/upload`, `GET /api/backups/<id>/download`, `POST /api/backups/<id>/restore` | admin | `backup_routes.py` |
| `POST /export_to_excel`, `POST /api/schedule/new` | admin | `schedule_admin_routes.py` |
| `GET /rooms`, `GET /api/rooms/availability` | logged in | `rooms_routes.py`, `rooms_report.py` |

Write requests carry the integer `epoch`. Errors are JSON `{ok: false, code, error}` with codes
`VALIDATION_ERROR` / `UNKNOWN_PROJECT` 400, `FORBIDDEN` 403, `NOT_FOUND` 404, `VERSION_CONFLICT` /
`EPOCH_CHANGED` / `COLUMN_CHANGED` / `ROOM_OCCUPIED` 409, `DATABASE_UNAVAILABLE` / `DATABASE_BUSY` 503.
The `error` text is in the language of the session (`gear_xls/i18n/api.json`). Mutating requests with a foreign
`Origin` get 403 `CSRF_FAILED`. `GET /api/changes` is not read-only: it runs the trial cleanup and
the daily automatic backup.

## Editor page

`/schedule` is built on every request by `editor_page.py` (~20 ms, no page file):
1. the skeleton without lessons from `generators/` (coordinator, structure, table); the grid covers
   09:00–20:00 and is widened to whole hours around every lesson;
2. in the first `<script>` of `<head>`: `window.CURRENT_USER/USER_ROLE/DISPLAY_NAME`,
   `SCHEDGEN_PROJECTS`, `SCHEDGEN_ACCESS` and `SCHEDGEN_I18N` (texts of the session's language), then
   `editor_page.HEAD_SCRIPTS` (`static/i18n.js`) and `static/nav.css`;
3. the snapshot of `/api/schedule` of the same read transaction in
   `<script type="application/json" id="schedgen-initial-data">`;
4. the external scripts `editor_page.PAGE_SCRIPTS`, each with `?v=<content hash>` (`asset_versions.py`).

| Script | Role |
|---|---|
| `static/i18n.js` | `SchedGenI18n`: `t(key, params)`, `html()` for `innerHTML`, `lang`, `locale` |
| `static/auth_ui.js` | `SchedGenAuthUI`: rights by `SCHEDGEN_ACCESS` (`canMutate`), nav bar, RU/DE switch, edit-mode switch (browser only), publication line for admin |
| `static/project_ui.js` | `SchedGenProjectUI`: booking blocks and dialog parts, the card on right click |
| `static/rooms_booking.js` | `SchedGenRoomsBooking`: booking slots of "Аудитории", "Забронировать" |
| `static/lesson_render.js` | `SchedGenLessonRender`: the only renderer of lesson blocks of every type |
| `static/schedule_store.js` | `SchedGenStore`: records, versions, epoch, feed polling, write actions, held records, notices |
| `static/lesson_gestures.js` | drag and resize of every record the role may change → `PATCH` of the changed fields |
| `static/lesson_edit.js` | create/edit dialogs through the store, 409/404 handling, conflict warning, columns, catalogs, "Сейчас в редакторе" |
| `static/individual_ui.js` | `SchedGenIndividualUI`: role-specific dialog fields, payloads and checks |
| `js_modules/trial_ui.js` | trial and rental date lists, trial conversion button |
| `static/backup_ui.js` | admin menu: create, upload, download and restore backups |
| `static/schedule_search_ui.js`, `static/rooms_schedule_focus.js` | search; jump from the rooms report to a free slot |

Embedded modules (`html_javascript.py`, one `DOMContentLoaded` handler; other scripts see only
what they export through `window.*`), in this order: `services/building_service`,
`services/grid_snap_service`, `services/block_drop_service`, `core`, `position`, `column_helpers`,
`column_delete`, `color_utils`, `adaptive_text_color`, `menu`, `dropdown_widget`,
`add_blocks_main`, `block_creation_dialog`, `block_utils`, `lesson_type_filter`, `compact_rows`,
`cell_hover_hint`, `block_content_sync`, `quick_add_mode`, `editing_update`, `delete_blocks`,
`block_resize`, `app_initialization`. Globals: `gridCellHeight`, `dayCellWidth`, `headerHeight`,
`daysOrder`, `timeInterval`, `borderWidth`, `gridStart`, `gridEnd` (minutes), `measuredTimeColWidth`,
`spiskiData` (catalogs, refreshed in place from the feed).

**Block.** `lesson_render.js` sets `data-block-id`, `data-version`, `data-lesson-type`,
`data-building`, `data-day`, `data-room`, `data-col-index` (by the column header with that room),
`data-start-row` = (start − gridStart) / 5, `data-row-span`, `data-start-time`, `data-end-time`,
`data-trial-dates` / `data-rental-dates`, a booking also `data-project`, `data-project-label`,
`data-has-comment` and `--project-color`; classes `activity-day-X`, `lesson-type-X`,
`conflict-block`. Content: five lines `subject / teacher / students / room / time` plus a line of
dates; empty teacher or students keep their line. Many modules read these attributes
(`position.js`, search, compact rows, filters, rooms focus, hover hint), so keep the set.

**Positioning.** `position.updateActivityPositions()` places each block by the bounding boxes of
its anchor cells `td.day-{day}[data-col][data-row]`; `data-start-row`/`data-row-span` are the
source of truth. `GridSnapService` takes the centre of the block's first cell when snapping.

**Control panel.** `#menuButton` → `#menuDropdown`: "Создать новое расписание" (admin in edit
mode), "Добавить колонку" (edit mode), backup items (admin), lesson-type filter; day buttons;
"Экспорт в Excel" (admin). z-index: header 4, column delete button 5, toolbar 9999, menu 10001,
store notice 10020, modal 10100.

## Two languages (Russian and German)

Every text of the editor interface — login, `/schedule`, `/rooms`, dialogs, notices, server
answers, admin tools — comes from the dictionary `gear_xls/i18n/*.json`: key → `{"ru", "de"}`,
plain text with named substitutions `{name}`, the markup stays in the code. A key starts with the
name of its file (`common`, `schedule`, `dialogs`, `edit`, `rooms`, `admin`, `api`).
- **Language:** the optional `lang` of the `users.json` record (`ru` | `de`, otherwise Russian) goes
  into the session at the login; the RU/DE switch (`POST /api/ui-language`) changes it until the
  logout. The login page shows both languages at once.
- **Server** (`i18n.py`): `t(key, lang, **params)`, `session_lang()` (Russian outside a request:
  GUI, scripts), `page_globals(lang)` — the page gets every text of its language but `api.*`. A
  missing text falls back to Russian with a warning in the log. An edit of the dictionary works
  after a restart of Flask.
- **Client:** `window.SchedGenI18n.t` in the external modules, `t` / `tHtml` in the embedded ones;
  dates by `SchedGenI18n.locale`.
- **Not translated:** Excel content, data, GUI, visualiser and published files, the server log.
- **`tests/test_i18n.py`** checks the dictionary (both languages, same substitutions, keys of the
  code exist) and scans the interface modules for Cyrillic outside it (module lists in the test).

## Publication (GUI 4/7/8, `scripts/publish_from_db.py`)

`publication.run(mode, …)`: expired trials removed → one read transaction → conflicts (publish:
refusal with a readable list; preview: warning) → empty public fields of group lessons (refusal)
→ snapshot `visualiser/schedule_snapshot.json` (`format: schedgen.publication_snapshot`, records in
the form of the Schedule sheet with English keys) → visualiser subprocess
`example_usage_enhanced.py --input-json schedule_snapshot.json [--lesson-type F]` → check the
outputs were rewritten → copy PDF and HTML to `copy_destination_path` of `config.json` (publish
only) → `meta.last_publication` (no journal row). Rooms keep their stored form (the visualiser does
not strip a first letter from snapshot rooms). PDFs by teacher and group are not built from the
database. TV (button 8) uses `visualiserTV/schedule_snapshot.json` and copies nothing.

Bookings carry `project`, `project_name`, `project_label`, `project_color` in the snapshot (no
comment); PDF and TV never show them. With `publication_html.two_files` of `config.json` one run
builds the PDF, a group HTML (only group lessons; the site and the trial portal read it) and a full
HTML (every type, bookings in project colours, `visualiser/booking_html.py`) and copies both HTML
under `group_file` / `full_file`; without the block — one HTML by the GUI filter as before.

## Excel

- **Export** (`excel_db_export.py`; menu "Экспорт в Excel" → `POST /export_to_excel`, GUI 7.0):
  one read of the database → `excel_exporter` → `gear_xls/excel_exports/schedule_export_<time>.xlsx`:
  sheet Schedule A–K with Russian headers, service columns L–P (`block_id`, `rental_dates_json`,
  `source_layer`, `color`, `block_metadata_json`), very hidden `__schedule_sync`
  (`format_version 1`, `source_base_revision` / `source_individual_revision` =
  `db:<epoch>:<seq of the last change of group / managed lessons>`, `snapshot_scope full`).
  Group rows carry no `block_id`. A project booking is a `rental` row (its dates, `project` in
  `block_metadata`, no colour or comment): Modul1 and the optimizer keep it as a fixed room booking,
  button 3 reads it back as the booking.
- **7.0** (`gui_services/preference_actions.py`): fresh export → `.xlsm` with `Modul1.bas` →
  macro `CreateSchedulePlanning` → `xlsx_initial/newpref.xlsx` (Plannung plus the provenance).
  The macro ends with a MsgBox the user closes.
- **Button 3** (`excel_db_import.py`): `excel_parser.parse_schedule` of an optimizer result or a
  Schedule export → group records → provenance check: `db:` equal to the current group revision →
  replace; another `db:` → refusal ("изменились после экспорта"); no or foreign provenance → only
  into a database without group lessons; `partial` → refusal. One transaction
  `repository.replace_dataset(lesson_types={"group"})` with a safety backup inside it and a new
  epoch. Managed records always stay from the database; differences go to the report.
- **"Новое расписание"** (`group_replacement.new_schedule`): deletes group lessons, sets the default
  columns (Villa 16, Kolibri 7 rooms on every day), keeps managed records; safety backup, new epoch.

## Backups and restore

`backup_manager.py`: ZIP v2 = `manifest.json` + `schedgen.sqlite3`, a snapshot by the sqlite3
backup API through a separate read connection (does not wait for or include a foreign open
write). Kinds `manual`, `safety`, `uploaded`, `auto`; a daily automatic backup on the first feed
poll or write of the day; only `auto` beyond the last 30 is deleted. `restore_manager.py`: strict
check, then one `replace_dataset` with a safety backup and a new epoch; other users keep working
and reload by the epoch. Archives of the former format v1 (JSON + HTML + spiski) are listed but
not restored from the interface: lay them out and run the migration with Flask stopped.

## Migration and rollback

`scripts/migrate_to_sqlite.py` (`storage/legacy_import.py`, `storage/legacy_export.py`):
- `dry-run --source-root ROOT --out REPORT.json` — reads the former files, writes nothing else;
- `apply --source-root ROOT --db NEW.sqlite3 --report REPORT.json` — refuses rejected records,
  legacy "Vermietung" markers, an active or failed restore, an existing target; builds a temporary
  file, compares it with the plan, renames it, re-reads the sources. The result is a closed file
  without `-wal`/`-shm`. Group lessons come from a published `base_schedule.json`, otherwise from
  `schedule.html`; managed ones keep their ids. Without the former files it creates an empty database;
- `export-legacy --db DB --out NEW_DIR` — the database back into `base_schedule.json` (published),
  `individual_lessons.json` and `spiski/*.txt` for the code before the database.

## ⚠️ Critical contract issue

The Excel export (`Schedule`) has **Russian** headers; the visualiser reads **English** names
(`subject, group, teacher, room, building, day, start_time, end_time, duration`) from
`optimized_schedule.xlsx` or the JSON snapshot. Do not treat them as interchangeable.

## Dependencies and artifacts

Flask, bcrypt, openpyxl and pandas (Excel exchange; Flask imports them only on the first export),
pywin32 (Excel automation, Windows). Artifacts (gitignored): `schedule_state/` (database),
`backups/`, `excel_exports/`, `config/`, logs in the project `logs/`.
