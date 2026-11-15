"""Publication of the schedule from the database (GUI buttons 4, 7, 8 and the CLI).

Publication (button 7, gear_xls/scripts/publish_from_db.py publish):
1. expired trial lessons are removed, then one read transaction gives the snapshot;
2. any conflict of the canonical rule (gear_xls.schedule_conflicts, the rule of the
   optimizer) refuses the publication before a file is written, and so do group lessons
   the public HTML would reject (empty public fields);
3. the snapshot is written as the input file of the visualiser (--input-json), which
   builds the main PDF and HTML; PDFs by teacher and group are not built from it;
4. the main PDF and HTML are copied to copy_destination_path of config.json (OneDrive);
5. meta.last_publication records who published which data_version and when.

Preview (button 4) builds the same files, only warns about conflicts and copies nothing.
TV (button 8) runs the TV visualiser on a snapshot of its own. Excel and the optimizer
take no part. The visualisers import their modules flat under the same names, so they
run as subprocesses (run_command).
"""
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field

from gear_xls import schedule_conflicts, schedule_view
from gear_xls.day_constants import DAY_TO_WEEKDAY
from gear_xls.runtime_paths import get_database_path, resolve_project_root
from gear_xls.storage import repository
from gear_xls.storage.db import open_db, utc_now

SNAPSHOT_FORMAT = "schedgen.publication_snapshot"
SNAPSHOT_VERSION = 1
SNAPSHOT_FILE = "schedule_snapshot.json"

PUBLISH, PREVIEW, TV = "publish", "preview", "tv"
VISUALISER_SCRIPT = "example_usage_enhanced.py"
# Directory and main outputs of each visualiser; the first two are copied on publication.
OUTPUTS = {
    "visualiser": ("enhanced_schedule_visualization.pdf", "enhanced_schedule_visualization.html"),
    "visualiserTV": ("enhanced_schedule_visualization_tv.pdf",),
}
LESSON_TYPE_FILTERS = ("all", "group", "individual", "nachhilfe", "trial", "non-group")

KIND_LABELS = {"teacher": "преподаватель", "room": "аудитория", "group": "группа"}
# Public fields of a group lesson; the visualiser's catalog_lesson refuses an empty one.
PUBLIC_FIELDS = (("subject", "название"), ("group", "группа"), ("teacher", "преподаватель"),
                 ("room", "аудитория"), ("building", "здание"))


def _minutes(clock):
    hours, minutes = clock.split(":")
    return int(hours) * 60 + int(minutes)


def _dates_json(lesson, kind):
    if lesson["lesson_type"] != kind:
        return ""
    return json.dumps(lesson.get(kind + "_dates") or [], ensure_ascii=False)


def schedule_record(lesson):
    """A database lesson in the form of the Schedule sheet the visualiser reads.

    The room is the stored one, without a building prefix: the visualiser does not strip
    a first letter from snapshot rooms.
    """
    return {
        "subject": lesson["subject"],
        "group": lesson["students"],
        "teacher": lesson["teacher"],
        "room": lesson["room"],
        "building": lesson["building"],
        "day": lesson["day"],
        "start_time": lesson["start_time"],
        "end_time": lesson["end_time"],
        "duration": _minutes(lesson["end_time"]) - _minutes(lesson["start_time"]),
        "lesson_type": lesson["lesson_type"],
        "trial_dates_json": _dates_json(lesson, "trial"),
        "rental_dates_json": _dates_json(lesson, "rental"),
        "block_id": lesson["id"],
    }


def _record_order(lesson):
    building = schedule_view.BUILDINGS.index(lesson["building"]) if lesson["building"] in schedule_view.BUILDINGS else 9
    return (DAY_TO_WEEKDAY.get(lesson["day"], 9), lesson["start_time"], building,
            schedule_view.natural_key(lesson["room"]), lesson["subject"], lesson["id"])


@dataclass
class Snapshot:
    data: dict
    lessons: list
    conflicts: list
    removed_trials: list = field(default_factory=list)


def take_snapshot(conn, *, author, today=None):
    """Expired trials are removed first; then one read transaction gives the records."""
    today = today or schedule_view.local_today()
    removed = repository.prune_expired_trials(conn, today=today).value or []
    state = repository.read_state(conn)
    lessons = sorted(state["lessons"], key=_record_order)
    data = {
        "format": SNAPSHOT_FORMAT,
        "version": SNAPSHOT_VERSION,
        "created_at": utc_now(),
        "created_by": author,
        "epoch": state["epoch"],
        "data_version": state["data_version"],
        "records": [schedule_record(lesson) for lesson in lessons],
    }
    return Snapshot(data, lessons, schedule_conflicts.find_conflicts(lessons, today), removed)


def _lesson_text(lesson):
    return f"«{lesson['subject']}» {lesson['start_time']}–{lesson['end_time']}, {lesson['building']} {lesson['room']}"


def describe_conflict(conflict, lessons_by_id):
    first, second = (lessons_by_id[lesson_id] for lesson_id in conflict["ids"])
    what = KIND_LABELS.get(conflict["kind"], conflict["kind"])
    if conflict["kind"] == "room":
        what += f" {first['building']} {first['room']}"
    elif conflict["kind"] == "teacher":
        what += f" {first['teacher']}"
    elif conflict["kind"] == "group":
        common = set(schedule_conflicts.group_names(second["students"]))
        what += " " + ", ".join(name for name in schedule_conflicts.group_names(first["students"])
                                if name in common)
    return (f"{what}: {conflict['day']} {conflict['start']}–{conflict['end']} — "
            f"{_lesson_text(first)} и {_lesson_text(second)}")


def conflict_lines(snapshot):
    by_id = {lesson["id"]: lesson for lesson in snapshot.lessons}
    return [describe_conflict(conflict, by_id) for conflict in snapshot.conflicts]


def html_problems(records, lesson_type_filter):
    """Group lessons the public HTML would refuse: an empty public field.

    The visualiser still checks the other HTML rules (lengths, limits, trial_intake of
    config.json) and stops with its own message.
    """
    if lesson_type_filter not in ("all", "group"):
        return []
    problems = []
    for record in records:
        if record["lesson_type"] != "group":
            continue
        missing = [label for key, label in PUBLIC_FIELDS if not str(record[key] or "").strip()]
        if missing:
            problems.append(
                f"{record['day']} {record['start_time']}–{record['end_time']}, {record['building']} "
                f"{record['room']}, «{record['subject']}»: не заполнено — {', '.join(missing)}")
    return problems


def write_snapshot(data, path):
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as target:
        json.dump(data, target, ensure_ascii=False, indent=1)
    os.replace(temporary, path)


def publication_mark(data, *, author, lesson_type_filter):
    return {
        "published_at": utc_now(),
        "published_by": author,
        "data_version": data["data_version"],
        "epoch": data["epoch"],
        "lesson_type_filter": lesson_type_filter,
        "lessons": len(data["records"]),
    }


# --- Steps ----------------------------------------------------------------------------

@dataclass
class Outcome:
    ok: bool
    title: str
    message: str
    # Conflicts or refused lessons; shown in full in the log, shortened in a dialog.
    details: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def subprocess_runner(log):
    """run_command of the CLI: the current Python, output line by line into log."""
    def run(argv, cwd):
        process = subprocess.Popen(
            [sys.executable, *argv], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for line in process.stdout:
            if line.rstrip():
                log(line.rstrip())
        return process.wait()
    return run


def _load_config(project_root):
    path = os.path.join(project_root, "config.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as source:
        config = json.load(source)
    return config if isinstance(config, dict) else {}


def copy_outputs(project_root, log):
    """Copy the main PDF and HTML like before; (ok, message). Disabled copying is no error."""
    config = _load_config(project_root)
    destination = str(config.get("copy_destination_path") or "")
    if not config.get("auto_copy_enabled", False):
        return True, "Копирование отключено в config.json (auto_copy_enabled)."
    if not destination:
        return False, "В config.json не задан copy_destination_path."
    if not os.path.isdir(destination):
        return False, f"Каталог назначения не существует: {destination}"
    for name in OUTPUTS["visualiser"]:
        try:
            shutil.copy2(os.path.join(project_root, "visualiser", name), os.path.join(destination, name))
        except OSError as exc:
            return False, f"Не удалось скопировать {name}: {exc}"
        log(f"Файл скопирован: {name}")
    return True, f"Файлы скопированы в {destination}"


def _mtimes(directory, names):
    paths = [os.path.join(directory, name) for name in names]
    return {path: os.path.getmtime(path) if os.path.exists(path) else None for path in paths}


def _shortened(lines, limit=15):
    shown = lines[:limit]
    if len(lines) > limit:
        shown.append(f"… и ещё {len(lines) - limit} (полный список — в логе)")
    return "\n".join("• " + line if not line.startswith("…") else line for line in shown)


def _refusal(title, intro, lines, log):
    log(intro)
    for line in lines:
        log("  • " + line)
    return Outcome(False, title, intro + "\n\n" + _shortened(lines), details=lines)


def run(mode, *, author, lesson_type_filter="all", project_root=None, run_command=None,
        log=print, today=None):
    """One run of publication, preview or TV; the result for a dialog or the CLI."""
    if mode not in (PUBLISH, PREVIEW, TV):
        raise ValueError(f"unknown mode: {mode}")
    if lesson_type_filter not in LESSON_TYPE_FILTERS:
        raise ValueError(f"unknown lesson type filter: {lesson_type_filter}")
    project_root = resolve_project_root(project_root)
    run_command = run_command or subprocess_runner(log)
    title = {PUBLISH: "Публикация", PREVIEW: "Предпросмотр", TV: "TV-визуализатор"}[mode]

    started = time.monotonic()
    try:
        with open_db(get_database_path(project_root)) as conn:
            snapshot = take_snapshot(conn, author=author, today=today)
    except Exception as exc:  # StorageError, a busy or unreadable database
        log(f"База расписания недоступна: {exc}")
        return Outcome(False, title, f"База расписания недоступна: {exc}")
    data = snapshot.data
    log(f"Снимок базы: {len(data['records'])} занятий, версия данных {data['data_version']}, эпоха {data['epoch']}.")
    if snapshot.removed_trials:
        log(f"Удалены прошедшие пробные занятия и разовые брони: {len(snapshot.removed_trials)}.")

    warnings = []
    conflicts = conflict_lines(snapshot)
    if conflicts and mode == PUBLISH:
        return _refusal("Публикация отклонена",
                        f"В расписании есть пересечения ({len(conflicts)}). Файлы не изменены и не "
                        "скопированы. Устраните пересечения в редакторе и опубликуйте снова.", conflicts, log)
    if conflicts:
        warnings.append(f"Пересечения ({len(conflicts)}): публикация будет отклонена, пока они есть.")
        log(warnings[-1])
        for line in conflicts:
            log("  • " + line)
    if mode != TV:
        problems = html_problems(data["records"], lesson_type_filter)
        if problems:
            return _refusal("Публикация отклонена" if mode == PUBLISH else "Предпросмотр не построен",
                            f"Публичный HTML не примет групповые занятия ({len(problems)}). Файлы не изменены. "
                            "Заполните поля в редакторе:", problems, log)

    package = "visualiserTV" if mode == TV else "visualiser"
    directory = os.path.join(project_root, package)
    write_snapshot(data, os.path.join(directory, SNAPSHOT_FILE))
    argv = ["-X", "utf8", "-u", VISUALISER_SCRIPT, "--input-json", SNAPSHOT_FILE]
    if mode != TV:  # TV keeps its own default: group lessons only
        argv += ["--lesson-type", lesson_type_filter]
    before = _mtimes(directory, OUTPUTS[package])
    log(f"Запуск визуализатора ({package}) по снимку базы...")
    returncode = run_command(argv, directory)
    if returncode != 0:
        log(f"ОШИБКА: визуализатор завершился с кодом {returncode}")
        return Outcome(False, title, "Визуализатор завершился с ошибкой. Подробности — в логе. "
                                     "Файлы не скопированы.", warnings=warnings)
    stale = [path for path, mtime in _mtimes(directory, OUTPUTS[package]).items()
             if mtime is None or mtime == before[path]]
    if stale:
        names = ", ".join(os.path.basename(path) for path in stale)
        log(f"ОШИБКА: визуализатор не обновил файлы: {names}")
        return Outcome(False, title, f"Визуализатор не обновил файлы: {names}. Файлы не скопированы.",
                       warnings=warnings)
    built = ", ".join(OUTPUTS[package])
    if mode != PUBLISH:
        message = (f"Готово: {built} (снимок базы: {len(data['records'])} занятий, "
                   f"версия данных {data['data_version']}).")
        if mode == PREVIEW:
            message += " В OneDrive не копировалось."
        log(message)
        return Outcome(True, title, "\n\n".join([message, *warnings]), warnings=warnings)

    copied, copy_message = copy_outputs(project_root, log)
    log(copy_message)
    if not copied:
        return Outcome(False, title, f"Файлы построены, но не скопированы: {copy_message}\n"
                                     "Отметка публикации не поставлена.")
    try:
        with open_db(get_database_path(project_root)) as conn:
            repository.mark_publication(conn, publication_mark(data, author=author,
                                                               lesson_type_filter=lesson_type_filter))
    except Exception as exc:
        log(f"ОШИБКА: отметка публикации не записана: {exc}")
        return Outcome(False, title, f"Файлы опубликованы ({copy_message}), но отметка публикации "
                                     f"в базе не записана: {exc}")
    message = (f"Опубликовано из базы: {len(data['records'])} занятий, версия данных {data['data_version']}. "
               f"{copy_message} ({time.monotonic() - started:.1f} с)")
    log(message)
    return Outcome(True, "Публикация выполнена", message)
