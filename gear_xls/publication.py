"""Publication of the schedule from the database (GUI buttons 4, 7, 8 and the CLI).

Publication (button 7, gear_xls/scripts/publish_from_db.py publish):
1. expired trials and dated project bookings are removed, then one read transaction gives
   the snapshot; bookings carry their dates and the key, name, label and color of the project;
2. any conflict of the canonical rule (gear_xls.schedule_conflicts, the rule of the
   optimizer) refuses the publication before a file is written, and so do group lessons
   the public HTML would reject (empty public fields);
3. the snapshot is written as the input file of the visualiser (--input-json). One run
   builds the main PDF (the GUI filter, never project bookings) and the HTML:
   - by default one HTML of the GUI filter;
   - with publication_html.two_files of config.json (html_settings) a group HTML, as the
     filter "group", and a full HTML of all types (--html-variants);
   PDFs by teacher and group are not built from the snapshot;
4. the PDF and the HTML are copied to copy_destination_path of config.json (OneDrive), the
   two HTML of the two-file mode under the names of publication_html;
5. meta.last_publication records who published which data_version and when.

Preview (button 4) builds the same files, only warns about conflicts and copies nothing.
TV (button 8) runs the TV visualiser on a snapshot of its own, without project bookings.
Excel and the optimizer take no part. The visualisers import their modules flat under the
same names, so they run as subprocesses (run_command).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field

from gear_xls import lesson_rules, projects, schedule_conflicts, schedule_view
from gear_xls.day_constants import DAY_TO_WEEKDAY
from gear_xls.runtime_paths import get_database_path, get_projects_json_path, resolve_project_root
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
# The two HTML of publication_html.two_files in visualiser/: groups only and all types.
GROUP_HTML = "enhanced_schedule_visualization_groups.html"
FULL_HTML = "enhanced_schedule_visualization_all.html"
HTML_CONFIG = "publication_html"
HTML_FILE_DEFAULTS = {"group_file": "Stundenplan_Gruppen.html", "full_file": "Stundenplan_alle_Aktivitaeten.html"}
_FORBIDDEN_NAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
# A booking whose key is missing from projects.json: the neutral color of the editor.
UNKNOWN_PROJECT_COLOR = "#78909c"
LESSON_TYPE_FILTERS = ("all", "group", "individual", "nachhilfe", "trial", "non-group")

KIND_LABELS = {"teacher": "преподаватель", "room": "аудитория", "group": "группа"}
# Public fields of a group lesson; the visualiser's catalog_lesson refuses an empty one.
PUBLIC_FIELDS = (("subject", "название"), ("group", "группа"), ("teacher", "преподаватель"),
                 ("room", "аудитория"), ("building", "здание"))


def _minutes(clock):
    hours, minutes = clock.split(":")
    return int(hours) * 60 + int(minutes)


def _dates_json(lesson, kind):
    # Project bookings keep their dates in rental_dates, like rentals.
    kinds = lesson_rules.BOOKING_TYPES if kind == "rental" else {kind}
    if lesson["lesson_type"] not in kinds:
        return ""
    return json.dumps(lesson.get(kind + "_dates") or [], ensure_ascii=False)


def project_fields(lesson, known):
    """Key, name, label and color of the project of a booking; known = projects.by_key().

    A key missing from projects.json is shown by itself in the neutral color, as in the editor.
    """
    key = lesson.get("project") or ""
    project = known.get(key)
    if project is None:
        return {"project": key, "project_name": key, "project_label": key, "project_color": UNKNOWN_PROJECT_COLOR}
    return {"project": key, "project_name": project["name"], "project_label": project["label"],
            "project_color": project["color"]}


def schedule_record(lesson, known_projects=None):
    """A database lesson in the form of the Schedule sheet the visualiser reads.

    The room is the stored one, without a building prefix: the visualiser does not strip
    a first letter from snapshot rooms. A project booking also gets project_fields.
    """
    record = {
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
    if lesson["lesson_type"] == "project":
        record.update(project_fields(lesson, known_projects or {}))
    return record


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


def take_snapshot(conn, *, author, today=None, known_projects=None, bookings=True):
    """Expired trials are removed first; then one read transaction gives the records.

    known_projects: projects.by_key() (projects.json by default). bookings=False leaves the
    project bookings out of the records (TV); the conflicts still see every lesson.
    """
    today = today or schedule_view.local_today()
    removed = repository.prune_expired_trials(conn, today=today).value or []
    state = repository.read_state(conn)
    lessons = sorted(state["lessons"], key=_record_order)
    known = projects.by_key() if known_projects is None else known_projects
    data = {
        "format": SNAPSHOT_FORMAT,
        "version": SNAPSHOT_VERSION,
        "created_at": utc_now(),
        "created_by": author,
        "epoch": state["epoch"],
        "data_version": state["data_version"],
        "records": [schedule_record(lesson, known) for lesson in lessons
                    if bookings or lesson["lesson_type"] != "project"],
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


def _plain_html_name(name):
    return (name.lower().endswith(".html") and len(name) > len(".html") and name.strip(" .") == name
            and not _FORBIDDEN_NAME_CHARS.search(name))


def html_settings(config):
    """None: one HTML of the GUI filter, as before. Two-file mode: {"group_file", "full_file"},
    the names in OneDrive. ValueError (a message for the user) for a malformed block."""
    block = config.get(HTML_CONFIG)
    if block is None:
        return None
    if not isinstance(block, dict):
        raise ValueError(f"{HTML_CONFIG} должен быть объектом")
    if not isinstance(block.get("two_files", False), bool):
        raise ValueError(f"{HTML_CONFIG}.two_files должен быть true или false")
    if not block.get("two_files", False):
        return None
    names = {}
    for key, default in HTML_FILE_DEFAULTS.items():
        name = block.get(key, default)
        if not isinstance(name, str) or not _plain_html_name(name):
            raise ValueError(f"{HTML_CONFIG}.{key}: нужно имя файла .html без каталога")
        names[key] = name
    if names["group_file"].casefold() == names["full_file"].casefold():
        raise ValueError(f"{HTML_CONFIG}: у группового и полного HTML должны быть разные имена")
    return names


def read_html_settings(project_root):
    """html_settings of config.json of project_root (GUI button 4.2)."""
    return html_settings(_load_config(resolve_project_root(project_root)))


def output_files(settings):
    """[(file in visualiser/, name in OneDrive)] of a publication or a preview."""
    pdf, html = OUTPUTS["visualiser"]
    if settings is None:
        return [(pdf, pdf), (html, html)]
    return [(pdf, pdf), (GROUP_HTML, settings["group_file"]), (FULL_HTML, settings["full_file"])]


def html_files(settings):
    """The HTML files in visualiser/ of a run: one, or the group and the full one."""
    return [name for name, _ in output_files(settings)[1:]]


def copy_outputs(project_root, log, config=None, files=None):
    """Copy the outputs (files: output_files) to OneDrive; (ok, message). Disabled copying
    is no error."""
    config = _load_config(project_root) if config is None else config
    files = output_files(None) if files is None else files
    destination = str(config.get("copy_destination_path") or "")
    if not config.get("auto_copy_enabled", False):
        return True, "Копирование отключено в config.json (auto_copy_enabled)."
    if not destination:
        return False, "В config.json не задан copy_destination_path."
    if not os.path.isdir(destination):
        return False, f"Каталог назначения не существует: {destination}"
    for name, target in files:
        try:
            shutil.copy2(os.path.join(project_root, "visualiser", name), os.path.join(destination, target))
        except OSError as exc:
            return False, f"Не удалось скопировать {name}: {exc}"
        log(f"Файл скопирован: {name}" + (f" → {target}" if target != name else ""))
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
        config = {} if mode == TV else _load_config(project_root)
        settings = html_settings(config)
    except (OSError, ValueError) as exc:  # JSONDecodeError is a ValueError
        log(f"config.json не прочитан: {exc}")
        return Outcome(False, title, f"config.json не прочитан: {exc}. Файлы не изменены.")
    known = projects.by_key(projects.load_projects(get_projects_json_path(project_root)))
    try:
        with open_db(get_database_path(project_root)) as conn:
            snapshot = take_snapshot(conn, author=author, today=today, known_projects=known,
                                     bookings=mode != TV)
    except Exception as exc:  # StorageError, a busy or unreadable database
        log(f"База расписания недоступна: {exc}")
        return Outcome(False, title, f"База расписания недоступна: {exc}")
    data = snapshot.data
    if settings:
        log(f"Два HTML ({HTML_CONFIG}): только групповые и все типы занятий.")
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
        # The group HTML of the two-file mode is always built.
        problems = html_problems(data["records"], "group" if settings else lesson_type_filter)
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
    if settings:
        argv += ["--html-variants", GROUP_HTML, FULL_HTML]
    outputs = OUTPUTS[package] if mode == TV else [name for name, _ in output_files(settings)]
    before = _mtimes(directory, outputs)
    log(f"Запуск визуализатора ({package}) по снимку базы...")
    returncode = run_command(argv, directory)
    if returncode != 0:
        log(f"ОШИБКА: визуализатор завершился с кодом {returncode}")
        return Outcome(False, title, "Визуализатор завершился с ошибкой. Подробности — в логе. "
                                     "Файлы не скопированы.", warnings=warnings)
    stale = [path for path, mtime in _mtimes(directory, outputs).items()
             if mtime is None or mtime == before[path]]
    if stale:
        names = ", ".join(os.path.basename(path) for path in stale)
        log(f"ОШИБКА: визуализатор не обновил файлы: {names}")
        return Outcome(False, title, f"Визуализатор не обновил файлы: {names}. Файлы не скопированы.",
                       warnings=warnings)
    built = ", ".join(outputs)
    if mode != PUBLISH:
        message = (f"Готово: {built} (снимок базы: {len(data['records'])} занятий, "
                   f"версия данных {data['data_version']}).")
        if mode == PREVIEW:
            message += " В OneDrive не копировалось."
        log(message)
        return Outcome(True, title, "\n\n".join([message, *warnings]), warnings=warnings)

    copied, copy_message = copy_outputs(project_root, log, config, output_files(settings))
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
