"""Migration of the web editor files into the SQLite database, and back for a rollback.

    dry-run       --source-root ROOT --out REPORT.json             (default; reads only)
    apply         --source-root ROOT --db NEW.sqlite3 --report REPORT.json
    export-legacy --db DB --out NEW_DIR

apply refuses rejected records, legacy markers and an active or failed restore.
It builds the database in a temporary file next to --db, compares it with the
plan, renames it without replacing anything and then compares the final file with
a fresh read of the sources. Source files are never modified. Run it while Flask
is stopped: an active lock.json holder is only reported.
"""
import argparse
import json
import os
import sys
import uuid

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from gear_xls.runtime_paths import get_schedule_state_dir  # noqa: E402
from gear_xls.storage import db, repository  # noqa: E402
from gear_xls.storage.legacy_export import export_legacy  # noqa: E402
from gear_xls.storage.legacy_import import build_plan, read_sources, source_fingerprint  # noqa: E402

SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")


class MigrationError(RuntimeError):
    pass


def _check_source_root(source_root):
    if not os.path.isdir(get_schedule_state_dir(os.path.abspath(source_root))):
        raise MigrationError(f"Нет каталога gear_xls/schedule_state в {source_root}")


def _write_report(report, path):
    with open(path, "w", encoding="utf-8") as target:
        json.dump(report, target, ensure_ascii=False, indent=2)


def dry_run(source_root, out_path, *, today=None):
    _check_source_root(source_root)
    plan = build_plan(read_sources(source_root), source_root=source_root, today=today)
    report = dict(plan["report"], mode="dry-run")
    _write_report(report, out_path)
    return report


def _comparable(lessons):
    """Managed lessons by id; group lessons as a sorted list without their (new) ids."""
    managed = {record["id"]: record for record in lessons if record["lesson_type"] != "group"}
    groups = sorted(json.dumps({key: value for key, value in record.items() if key != "id"},
                               ensure_ascii=False, sort_keys=True)
                    for record in lessons if record["lesson_type"] == "group")
    return managed, groups


def verify_database(conn, plan):
    """Problems found comparing the database with a plan; [] when they match."""
    problems = []
    integrity = db.integrity_check(conn)
    if integrity != ["ok"]:
        problems.append(f"integrity_check: {integrity[:5]}")
    state = repository.read_state(conn)
    stored = [{key: value for key, value in record.items() if key != "version"} for record in state["lessons"]]
    if any(record["version"] != 1 for record in state["lessons"]):
        problems.append("не все записи имеют версию 1")
    if _comparable(stored) != _comparable(plan["lessons"]):
        problems.append("занятия базы не совпадают с источником")
    columns = sorted((c["building"], c["day"], c["room"]) for c in state["columns"])
    if columns != sorted((c["building"], c["day"], c["room"]) for c in plan["columns"]):
        problems.append("колонки базы не совпадают с источником")
    if state["catalog"] != plan["catalog"]:
        problems.append("справочники базы не совпадают с источником")
    if state["epoch"] != 1 or state["data_version"] != 0:
        problems.append(f"эпоха {state['epoch']} и data_version {state['data_version']} вместо 1 и 0")
    return problems


def _remove_quietly(path):
    for candidate in (path,) + tuple(path + suffix for suffix in SIDECAR_SUFFIXES):
        try:
            os.remove(candidate)
        except FileNotFoundError:
            pass


def _rename_no_replace(source, target):
    if os.name == "nt":
        os.rename(source, target)  # FileExistsError if the target appeared meanwhile
    else:
        os.link(source, target)
        os.unlink(source)


def apply(source_root, db_path, report_path, *, today=None):
    _check_source_root(source_root)
    db_path = os.path.abspath(db_path)
    if not os.path.isdir(os.path.dirname(db_path)):
        raise MigrationError(f"Нет каталога для базы: {os.path.dirname(db_path)}")
    existing = [db_path + suffix for suffix in ("",) + SIDECAR_SUFFIXES if os.path.exists(db_path + suffix)]
    if existing:
        raise MigrationError(f"Файл базы уже существует и не перезаписывается: {', '.join(existing)}")
    data = read_sources(source_root)
    plan = build_plan(data, source_root=source_root, today=today)
    report = dict(plan["report"], mode="apply", db=db_path)
    if not report["apply_allowed"]:
        _write_report(report, report_path)
        raise MigrationError("apply отклонён: " + "; ".join(report["blocking_reasons"]))

    migration_info = {
        "migrated_at": db.utc_now(),
        "source_root": report["source_root"],
        "source_files": report["sources"]["files"],
        "base_published_at": report["sources"]["base_published_at"],
        "base_published_by": report["sources"]["base_published_by"],
        "individual_last_modified": report["sources"]["individual_last_modified"],
        "counts": report["counts"],
    }
    temp_path = f"{db_path}.tmp-{uuid.uuid4().hex[:12]}"
    try:
        with db.open_db(temp_path, create=True) as conn:
            repository.load_initial_dataset(conn, plan["lessons"], plan["columns"], plan["catalog"],
                                            migration_info=migration_info)
            problems = verify_database(conn, plan)
        leftovers = [temp_path + suffix for suffix in SIDECAR_SUFFIXES if os.path.exists(temp_path + suffix)]
        if leftovers:
            problems.append(f"после закрытия остались файлы {leftovers}")
        if problems:
            raise MigrationError("временная база не прошла сверку: " + "; ".join(problems))
        _rename_no_replace(temp_path, db_path)
    except BaseException:
        _remove_quietly(temp_path)
        raise

    fresh = read_sources(source_root)
    problems = []
    if source_fingerprint(fresh) != source_fingerprint(data):
        problems.append("исходные файлы изменились во время миграции")
    with db.open_db(db_path) as conn:
        problems += verify_database(conn, build_plan(fresh, source_root=source_root, today=today))
    report["verification"] = {"after_rename": "ok" if not problems else problems}
    _write_report(report, report_path)
    if problems:
        # The file was created by this run a moment ago; a mismatching database must not stay in place.
        _remove_quietly(db_path)
        raise MigrationError("созданная база не совпала с источником и удалена: " + "; ".join(problems))
    return report


def export_legacy_files(db_path, out_dir):
    with db.open_db(db_path) as conn:
        integrity = db.integrity_check(conn)
        if integrity != ["ok"]:
            raise MigrationError(f"integrity_check: {integrity[:5]}")
        state = repository.read_state(conn)
    written = export_legacy(state, out_dir)
    return {"db": os.path.abspath(db_path), "out": os.path.abspath(out_dir), "epoch": state["epoch"],
            "data_version": state["data_version"], "files": written,
            "lessons": len(state["lessons"])}


def _print_report(report, path):
    counts = report["counts"]
    print(f"Отчёт: {path}")
    print(f"Занятий: {counts['lessons']} {counts['by_type']}; колонок: {counts['columns']}; "
          f"справочники: {counts['catalog']}")
    print(f"Групповые из {report['sources']['group_source']}, управляемые из {report['sources']['managed_source']}")
    for title, key in (("Отклонено", "rejected"), ("Legacy", "legacy")):
        for entry in report[key]:
            print(f"{title}: {entry['source']}[{entry['index']}] {entry['subject']!r} — {entry['reason']}")
    if report["expired_trials"]:
        print(f"Просроченные trial (перенесутся, их удалит первая очистка): {len(report['expired_trials'])}")
    for warning in report["warnings"]:
        print(f"Предупреждение: {warning}")
    print("apply возможен" if report["apply_allowed"] else "apply невозможен: " + "; ".join(report["blocking_reasons"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Перенос данных редактора в SQLite (по умолчанию dry-run)")
    sub = parser.add_subparsers(dest="command")
    dry = sub.add_parser("dry-run")
    dry.add_argument("--source-root", required=True)
    dry.add_argument("--out", required=True)
    app = sub.add_parser("apply")
    app.add_argument("--source-root", required=True)
    app.add_argument("--db", required=True)
    app.add_argument("--report", required=True)
    back = sub.add_parser("export-legacy")
    back.add_argument("--db", required=True)
    back.add_argument("--out", required=True)
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0].startswith("--"):
        args_list.insert(0, "dry-run")
    args = parser.parse_args(args_list)
    try:
        if args.command == "dry-run":
            _print_report(dry_run(args.source_root, args.out), args.out)
        elif args.command == "apply":
            report = apply(args.source_root, args.db, args.report)
            _print_report(report, args.report)
            print(f"База создана и сверена: {report['db']}")
        elif args.command == "export-legacy":
            print(json.dumps(export_legacy_files(args.db, args.out), ensure_ascii=False, indent=2))
        else:
            parser.print_help()
            return 2
    except (MigrationError, db.StorageError, FileExistsError) as exc:
        print(f"ОТКАЗ: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
