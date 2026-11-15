"""Button 3: an optimization result (or a Schedule export) replaces the group lessons.

1. excel_parser.parse_schedule reads the workbook: the optimizer output and the editor
   export alike.
2. Group rows become lessons of the storage rules (gear_xls.storage.records); a row that
   fails them refuses the load. Rooms lose their building prefix; a group lesson without
   a color gets the color of its group (ColorService), as in the editor.
3. Provenance (__schedule_sync, source_base_revision, see gear_xls.excel_db_export):
   - "db:<epoch>:<seq>" equal to the current group lessons: they are replaced;
   - another "db:" value: refused, the group lessons changed after the export;
   - none (a fresh optimization of schedule_planning) or a foreign one: only into an
     empty group layer, i.e. after «Новое расписание» (the rule of rental-fix);
   - snapshot_scope = partial: refused.
4. Managed rows are never applied: the database is their source. Their differences
   from the database go to the report; a project booking comes back as a rental row with
   block_metadata.project (file_lesson) and is compared as the booking.
5. One transaction (gear_xls.group_replacement): the provenance is checked again inside
   it, then a safety backup; the epoch grows.
6. Report: numbers, differences of managed lessons, conflicts after the load.
"""
import logging
import os

from gear_xls import backup_manager, excel_parser, publication, schedule_conflicts, schedule_view
from gear_xls.api_messages import validation_message
from gear_xls.group_replacement import (
    OPTIMIZER_RESULT_REASON, ReplacementRefused, group_count, replace_group_lessons, summary,
)
from gear_xls.lesson_rules import BOOKING_TYPES, MANAGED_TYPES, PROJECT_KEY_PATTERN
from gear_xls.publication import Outcome
from gear_xls.room_name_utils import normalize_room_name
from gear_xls.runtime_paths import get_database_path
from gear_xls.schedule_exchange import ScheduleExchangeError
from gear_xls.services.color_service import ColorService
from gear_xls.storage import repository
from gear_xls.storage.db import open_db
from gear_xls.storage.records import prepare_lesson

logger = logging.getLogger(__name__)

TITLE = "Загрузка результата оптимизации"
UNCHANGED = "База не изменена."
PARTIAL_MESSAGE = ("Файл содержит частичный снимок расписания (snapshot_scope = partial): "
                   "заменить им групповые занятия нельзя. " + UNCHANGED)
CHANGED_MESSAGE = ("Групповые занятия изменились после экспорта, сделайте новый экспорт (кнопка 7.0) "
                   "и повторите оптимизацию. " + UNCHANGED)
NOT_EMPTY_MESSAGE = (
    "В файле нет отметки экспорта из этой базы (например, это свежая оптимизация из schedule_planning). "
    "Такой файл загружается только в пустое расписание, а в базе сейчас групповых занятий: {count}. "
    "Выполните «Новое расписание» в меню редактора (прежнее состояние сохранится в страховочной копии) "
    "или загрузите результат, полученный из экспорта базы (кнопка 7.0). " + UNCHANGED)
COMPARED_FIELDS = (
    ("lesson_type", "тип"), ("building", "здание"), ("day", "день"), ("room", "аудитория"),
    ("start_time", "начало"), ("end_time", "конец"), ("subject", "название"), ("teacher", "преподаватель"),
    ("students", "ученики"), ("trial_dates", "даты пробного"), ("rental_dates", "даты аренды"),
    ("project", "проект"),
)
SHOWN_LINES = 10


def _text(value):
    return "" if value is None else str(value).strip()


def _value(value):
    return ", ".join(sorted(value)) if isinstance(value, list) else _text(value)


def describe(lesson):
    return (f"«{lesson['subject']}» {lesson['day']} {lesson['start_time']}–{lesson['end_time']}, "
            f"{lesson['building']} {lesson['room']}")


def _booking_project(row):
    """The project key of a rental row that is a project booking (excel_db_export.export_row)."""
    key = (row.get("block_metadata") or {}).get("project")
    if row["lesson_type"] == "rental" and isinstance(key, str) and PROJECT_KEY_PATTERN.fullmatch(key):
        return key
    return None


def file_lesson(row):
    """A parsed Schedule row as a database lesson without id and version; a rental row with
    block_metadata.project is the project booking it was exported from."""
    building = _text(row["building"])
    project = _booking_project(row)
    metadata = row.get("block_metadata") or {}
    if project:
        metadata = {key: value for key, value in metadata.items() if key != "project"}
    lesson = {
        "lesson_type": "project" if project else row["lesson_type"],
        "building": building,
        "day": _text(row["day"]),
        "room": normalize_room_name(_text(row["room"]), building),
        "start_time": _text(row["start_time"]),
        "end_time": _text(row["end_time"]),
        "subject": _text(row["subject"]),
        "teacher": _text(row["teacher"]),
        "students": _text(row["students"]),
        "color": _text(row.get("color")) or None,
        "metadata": metadata,
    }
    if lesson["lesson_type"] == "trial":
        lesson["trial_dates"] = list(row["trial_dates"])
    if lesson["lesson_type"] in BOOKING_TYPES:
        lesson["rental_dates"] = list(row["rental_dates"])
    if project:
        lesson["project"] = project
    if lesson["lesson_type"] == "group" and not lesson["color"]:
        lesson["color"] = ColorService.get_color_for_group(lesson["students"])
    return lesson


def read_workbook(path):
    """(rows, sync_metadata) of the Schedule sheet; ScheduleExchangeError or ValueError otherwise."""
    activities = excel_parser.parse_schedule(path)
    if not activities:
        raise ValueError("нет листа Schedule с занятиями")
    return list(activities.values()), activities.sync_metadata


def origin_refusal(sync_metadata, current_revision, groups_in_database):
    """Why the workbook may not replace the group lessons now, or None."""
    if sync_metadata is not None and sync_metadata["snapshot_scope"] != "full":
        return PARTIAL_MESSAGE
    origin = sync_metadata["source_base_revision"] if sync_metadata is not None else ""
    if origin.startswith(repository.DB_REVISION_PREFIX):
        if origin == current_revision:
            return None
        return f"{CHANGED_MESSAGE} (Экспорт: {origin}, база сейчас: {current_revision}.)"
    if groups_in_database:
        return NOT_EMPTY_MESSAGE.format(count=groups_in_database)
    return None


def managed_differences(file_rows, database_lessons):
    """Lines about managed rows of the file that differ from the database, by id."""
    stored = {lesson["id"]: lesson for lesson in database_lessons if lesson["lesson_type"] in MANAGED_TYPES}
    lines, seen = [], set()
    for row in file_rows:
        lesson = file_lesson(row)
        lesson_id = _text(row.get("block_id"))
        current = stored.get(lesson_id)
        if current is None:
            lines.append(f"в базе нет: {describe(lesson)}" + (f" (ID {lesson_id})" if lesson_id else ""))
            continue
        seen.add(lesson_id)
        changed = [f"{label} {_value(current.get(key)) or '—'} → {_value(lesson.get(key)) or '—'}"
                   for key, label in COMPARED_FIELDS if _value(current.get(key)) != _value(lesson.get(key))]
        if changed:
            lines.append(f"в файле иначе: {describe(current)} — {'; '.join(changed)}")
    lines.extend(f"нет в файле: {describe(lesson)}" for lesson_id, lesson in stored.items() if lesson_id not in seen)
    return lines


def _listed(intro, lines):
    shown = [intro] + ["• " + line for line in lines[:SHOWN_LINES]]
    if len(lines) > SHOWN_LINES:
        shown.append(f"… и ещё {len(lines) - SHOWN_LINES} (полный список — в логе)")
    return "\n".join(shown)


def _log_section(log, intro, lines):
    log(intro)
    for line in lines:
        log("  • " + line)


def _refusal(message, lines, log):
    _log_section(log, message, lines)
    return Outcome(False, TITLE, _listed(message, lines) if lines else message, details=lines)


def load_workbook(path, *, author, display_name=None, project_root=None, today=None, log=print):
    """One load of button 3; the Outcome for the dialog."""
    name = os.path.basename(path)
    try:
        rows, metadata = read_workbook(path)
    except (ScheduleExchangeError, ValueError) as exc:
        return _refusal(f"Файл «{name}» не прочитан: {exc}. {UNCHANGED}", [], log)
    groups, problems = [], []
    for row in rows:
        if row["lesson_type"] != "group":
            continue
        lesson = file_lesson(row)
        _, error = prepare_lesson(lesson)
        if error:
            problems.append(f"{describe(lesson)}: {validation_message(error)}")
        else:
            groups.append(lesson)
    if problems:
        return _refusal(f"Групповые занятия файла не проходят проверку ({len(problems)}). {UNCHANGED}", problems, log)
    if not groups:
        return _refusal(f"В файле «{name}» нет групповых занятий: загружать нечего. {UNCHANGED}", [], log)
    log(f"Файл «{name}»: групповых занятий {len(groups)}, остальных {len(rows) - len(groups)}, "
        f"отметка экспорта: {metadata['source_base_revision'] if metadata else 'нет'}.")

    def check(conn):
        message = origin_refusal(metadata, repository.layer_revision(conn, {"group"}), group_count(conn))
        if message:
            raise ReplacementRefused(message)

    try:
        result = replace_group_lessons(
            groups, author=author, display_name=display_name or author, reason=OPTIMIZER_RESULT_REASON,
            comment=f"Перед загрузкой {name}", check=check, project_root=project_root,
            details={"source_file": name, "source_revision": metadata["source_base_revision"] if metadata else None})
    except ReplacementRefused as exc:
        return _refusal(exc.message, exc.details, log)
    except backup_manager.BackupError as exc:
        return _refusal(f"Страховочная копия не создана: {exc.message} {UNCHANGED}", [], log)
    if not result.ok:  # the rows passed the same rules above
        return _refusal(f"Данные файла не проходят проверку: {validation_message(result.message)} {UNCHANGED}", [], log)
    answer = summary(result)
    logger.info("Optimizer result %s loaded by %s: epoch %s, safety backup %s", name, author, answer["epoch"],
                answer["safety_backup"]["id"])

    with open_db(get_database_path(project_root)) as conn:
        lessons = repository.read_state(conn)["lessons"]
    differences = managed_differences([row for row in rows if row["lesson_type"] != "group"], lessons)
    by_id = {lesson["id"]: lesson for lesson in lessons}
    conflicts = [publication.describe_conflict(conflict, by_id)
                 for conflict in schedule_conflicts.find_conflicts(lessons, today or schedule_view.local_today())]

    message = (f"Загружено групповых занятий: {len(groups)} (было {answer['removed_group_lessons']}). "
               "Индивидуальные, Nachhilfe, пробные занятия, аренда и брони проектов не изменены: "
               "их источник — база. "
               f"Прежнее состояние — в страховочной копии {answer['safety_backup']['id']}.")
    log(message)
    sections, warnings = [message], []
    if differences:
        warnings.append(f"Управляемые занятия файла расходятся с базой ({len(differences)}), в базу они не загружались:")
        _log_section(log, warnings[-1], differences)
        sections.append(_listed(warnings[-1], differences))
    if conflicts:
        warnings.append(f"Пересечения после загрузки ({len(conflicts)}): публикация будет отклонена, пока они есть.")
        _log_section(log, warnings[-1], conflicts)
        sections.append(_listed(warnings[-1], conflicts))
    return Outcome(True, "Результат оптимизации загружен", "\n\n".join(sections),
                   details=differences + conflicts, warnings=warnings)
