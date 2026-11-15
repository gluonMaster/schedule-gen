"""Conversion of lessons into project bookings (Frauentreff entered as individual lessons, …).

    plan  --db COPY --out PLAN.json [--projects projects.json]
    apply --db COPY --plan PLAN.json [--projects projects.json] [--report REPORT.json]

Only for a closed local copy of the database (no -wal/-shm next to it): never the server
file over SMB. Opening a copy of an older schema migrates it, like the server does.

plan lists the candidates: lessons that are neither group lessons nor bookings and whose
subject, teacher or students contain the name of a project (case-insensitive). An entry
gives the id, the version, the current fields and the proposed project ("project"; all
matching ones in "matches"). Edit the plan before apply: delete entries that are no
bookings, change "project" where another one is meant.

apply converts the entries in one transaction (gear_xls.storage.project_conversion): an entry
whose lesson changed after the plan (another version) is skipped, so is one that is already
converted; a second apply of the same plan changes nothing. Every converted lesson gets a
journal row by "migration". The report lists converted and skipped entries and the conflicts
of the converted bookings afterwards.
"""
import argparse
import json
import os
import sys
from datetime import date

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from gear_xls import projects, schedule_conflicts  # noqa: E402
from gear_xls.api_messages import validation_message  # noqa: E402
from gear_xls.day_constants import DAY_TO_WEEKDAY  # noqa: E402
from gear_xls.publication import describe_conflict  # noqa: E402
from gear_xls.runtime_paths import get_projects_json_path  # noqa: E402
from gear_xls.storage import db, project_conversion, repository  # noqa: E402

PLAN_FORMAT = "schedgen.project_conversion_plan"
PLAN_VERSION = 1
SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")
SHOWN_FIELDS = ("lesson_type", "building", "day", "room", "start_time", "end_time", "subject", "teacher",
                "students", "color", "trial_dates", "rental_dates")
SKIP_TEXTS = {
    project_conversion.MISSING: "записи нет в базе",
    project_conversion.CONVERTED: "уже бронь этого проекта",
    project_conversion.NOT_CONVERTIBLE: "тип записи не переносится",
    project_conversion.CHANGED: "запись изменена после плана",
    project_conversion.RULES: "не проходит правила брони",
}


class ConversionError(RuntimeError):
    pass


def check_closed_copy(db_path):
    """The script works on a closed local copy only."""
    if db_path.startswith(("\\\\", "//")):
        raise ConversionError(f"База по сетевому пути не открывается: {db_path}. Возьмите закрытую копию.")
    if not os.path.isfile(db_path):
        raise ConversionError(f"Нет файла базы: {db_path}")
    open_files = [db_path + suffix for suffix in SIDECAR_SUFFIXES if os.path.exists(db_path + suffix)]
    if open_files:
        raise ConversionError(f"База не закрыта (есть {', '.join(open_files)}): нужна закрытая копия.")


def load_projects(path):
    path = path or get_projects_json_path()
    if not os.path.isfile(path):
        raise ConversionError(f"Нет файла проектов: {path}")
    with open(path, encoding="utf-8") as source:
        try:
            return projects.parse_projects(json.load(source))
        except ValueError as exc:
            raise ConversionError(f"{path}: {exc}") from exc


def describe(lesson):
    return (f"«{lesson['subject']}» ({lesson['lesson_type']}) {lesson['day']} {lesson['start_time']}–"
            f"{lesson['end_time']}, {lesson['building']} {lesson['room']}")


def _order(lesson):
    return (DAY_TO_WEEKDAY.get(lesson["day"], 9), lesson["start_time"], lesson["building"], lesson["room"],
            lesson["id"])


def candidates(lessons, project_list):
    """Plan entries: lessons of convertible types that mention a project name."""
    entries = []
    for lesson in sorted(lessons, key=_order):
        if lesson["lesson_type"] not in project_conversion.CONVERTIBLE_TYPES:
            continue
        text = [str(lesson.get(key) or "").casefold() for key in ("subject", "teacher", "students")]
        matches = [project["key"] for project in project_list
                   if any(project["name"].casefold() in value for value in text)]
        if matches:
            entries.append({"id": lesson["id"], "version": lesson["version"], "project": matches[0],
                            "matches": matches,
                            "current": {key: lesson[key] for key in SHOWN_FIELDS if key in lesson}})
    return entries


def make_plan(db_path, out_path, *, projects_path=None):
    check_closed_copy(db_path)
    project_list = load_projects(projects_path)
    with db.open_db(db_path) as conn:
        state = repository.read_state(conn)
    plan = {
        "format": PLAN_FORMAT,
        "version": PLAN_VERSION,
        "created_at": db.utc_now(),
        "db": os.path.abspath(db_path),
        "data_version": state["data_version"],
        "projects": {project["key"]: project["name"] for project in project_list},
        "entries": candidates(state["lessons"], project_list),
    }
    with open(out_path, "w", encoding="utf-8") as target:
        json.dump(plan, target, ensure_ascii=False, indent=2)
    return plan


def read_plan(path, known_keys):
    """[{"id", "version", "project"}] of an edited plan; ConversionError for a broken one."""
    try:
        with open(path, encoding="utf-8") as source:
            plan = json.load(source)
    except (OSError, ValueError) as exc:
        raise ConversionError(f"План не прочитан: {exc}") from exc
    if not isinstance(plan, dict) or plan.get("format") != PLAN_FORMAT or not isinstance(plan.get("entries"), list):
        raise ConversionError(f"{path}: это не план переноса ({PLAN_FORMAT})")
    entries, seen = [], set()
    for index, entry in enumerate(plan["entries"]):
        lesson_id = entry.get("id") if isinstance(entry, dict) else None
        version = entry.get("version") if isinstance(entry, dict) else None
        project = entry.get("project") if isinstance(entry, dict) else None
        if not isinstance(lesson_id, str) or not lesson_id or lesson_id in seen:
            raise ConversionError(f"План, запись {index}: нет id или он повторяется")
        if not isinstance(version, int) or isinstance(version, bool):
            raise ConversionError(f"План, запись {index}: version должна быть числом")
        if project not in known_keys:
            raise ConversionError(f"План, запись {index}: проекта {project!r} нет в файле проектов")
        seen.add(lesson_id)
        entries.append({"id": lesson_id, "version": version, "project": project})
    return entries


def apply_plan(db_path, plan_path, *, projects_path=None, today=None):
    check_closed_copy(db_path)
    project_list = load_projects(projects_path)
    entries = read_plan(plan_path, {project["key"] for project in project_list})
    today = today or date.today()
    with db.open_db(db_path) as conn:
        result = project_conversion.convert_to_project(conn, entries, today=today)
        lessons = repository.read_state(conn)["lessons"]
    converted_ids = {record["id"] for record in result.converted}
    by_id = {lesson["id"]: lesson for lesson in lessons}
    conflicts = [describe_conflict(conflict, by_id) for conflict in schedule_conflicts.find_conflicts(lessons, today)
                 if converted_ids & set(conflict["ids"])]
    return {
        "db": os.path.abspath(db_path),
        "plan": os.path.abspath(plan_path),
        "data_version": result.data_version,
        "converted": [{"id": record["id"], "project": record["project"], "lesson": describe(record)}
                      for record in result.converted],
        "skipped": [{"id": item["id"], "reason": SKIP_TEXTS[item["reason"]]
                     + (f": {validation_message(item['error'])}" if item["error"] else ""),
                     "lesson": describe(item["current"]) if item["current"] else None}
                    for item in result.skipped],
        "conflicts": conflicts,
    }


def print_plan(plan, path):
    print(f"План: {path}; кандидатов: {len(plan['entries'])}")
    for entry in plan["entries"]:
        others = [key for key in entry["matches"] if key != entry["project"]]
        print(f"  {entry['id']} v{entry['version']}: {describe(dict(entry['current'], id=entry['id']))} → "
              f"{entry['project']}" + (f" (ещё совпадает: {', '.join(others)})" if others else ""))
    print("Удалите из плана лишние записи и поправьте project, затем выполните apply.")


def print_report(report):
    print(f"Перенесено в брони: {len(report['converted'])}")
    for item in report["converted"]:
        print(f"  {item['id']}: {item['lesson']} → {item['project']}")
    print(f"Пропущено: {len(report['skipped'])}")
    for item in report["skipped"]:
        print(f"  {item['id']}: {item['reason']}" + (f" — {item['lesson']}" if item["lesson"] else ""))
    print(f"Пересечения перенесённых броней: {len(report['conflicts'])}")
    for line in report["conflicts"]:
        print(f"  {line}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Перенос записей в брони проектов (закрытая копия базы)")
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan")
    plan.add_argument("--db", required=True)
    plan.add_argument("--out", required=True)
    plan.add_argument("--projects", help="projects.json (по умолчанию gear_xls/config/projects.json)")
    app = sub.add_parser("apply")
    app.add_argument("--db", required=True)
    app.add_argument("--plan", required=True)
    app.add_argument("--projects", help="projects.json (по умолчанию gear_xls/config/projects.json)")
    app.add_argument("--report", help="отчёт в JSON")
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            print_plan(make_plan(args.db, args.out, projects_path=args.projects), args.out)
        else:
            report = apply_plan(args.db, args.plan, projects_path=args.projects)
            if args.report:
                with open(args.report, "w", encoding="utf-8") as target:
                    json.dump(report, target, ensure_ascii=False, indent=2)
            print_report(report)
    except (ConversionError, db.StorageError) as exc:
        print(f"ОТКАЗ: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
