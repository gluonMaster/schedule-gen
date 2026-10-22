"""Reading the former editor files into storage records: the migration plan.

Sources, all only read: gear_xls/schedule_state/base_schedule.json,
individual_lessons.json, lock.json, restore_status.json,
gear_xls/html_output/schedule.html and spiski/*.txt. Nothing is repaired: a record
that does not pass the storage rules is listed as rejected, an exact
"Vermietung" subject outside rental as a legacy marker; both block apply.
"""
import hashlib
import json
import os
import uuid
from collections import Counter
from datetime import date

from gear_xls import lesson_rules
from gear_xls.day_constants import WEB_EDITOR_DAY_SET
from gear_xls.html_block_parser import iter_activity_blocks, parse_room_columns
from gear_xls.lesson_type_utils import is_legacy_rental_subject
from gear_xls.room_name_utils import normalize_room_name
from gear_xls.runtime_paths import SPISKI_FILE_MAP, get_gear_xls_dir, get_schedule_state_dir, get_spiski_dir
from gear_xls.storage.records import DATE_FIELDS, DERIVED_FIELDS, LESSON_FIELDS, prepare_lesson
from gear_xls.storage.schema import CATALOG_KEYS

REPORT_FORMAT = "schedgen.sqlite_migration_report"
EDITOR_GRID = ("09:00", "20:00")
_DATA_FIELDS = frozenset(LESSON_FIELDS) | frozenset(DATE_FIELDS)
# Identity and layer marks of the former files (the publication from the DOM wrote
# block_id "" and source_layer "base" into every group block). The database keeps them
# as id and lesson_type; in metadata the Excel export would refuse them.
_LEGACY_SERVICE_FIELDS = frozenset({"block_id", "source_layer"})


def source_paths(source_root):
    root = os.path.abspath(source_root)
    state_dir = get_schedule_state_dir(root)
    # The former editor files; the modules that wrote them are gone.
    paths = {
        "base_schedule": os.path.join(state_dir, "base_schedule.json"),
        "individual_lessons": os.path.join(state_dir, "individual_lessons.json"),
        "schedule_html": os.path.join(get_gear_xls_dir(root), "html_output", "schedule.html"),
        "lock": os.path.join(state_dir, "lock.json"),
        "restore_status": os.path.join(state_dir, "restore_status.json"),
    }
    for key, filename in SPISKI_FILE_MAP.items():
        paths["spiski:" + key] = os.path.join(get_spiski_dir(root), filename)
    return paths


def read_sources(source_root):
    """{name: bytes or None} for every source file; the bytes are the plan's only input."""
    data = {}
    for name, path in source_paths(source_root).items():
        try:
            with open(path, "rb") as source:
                data[name] = source.read()
        except FileNotFoundError:
            data[name] = None
    return data


def source_fingerprint(data):
    return {name: hashlib.sha256(raw).hexdigest() if raw is not None else None for name, raw in data.items()}


class _Plan:
    def __init__(self, today):
        self.today = today
        self.lessons = []
        self.rejected = []
        self.legacy = []
        self.problems = []
        self.warnings = []
        self._ids = set()

    def entry(self, source, index, block, reason):
        block = block if isinstance(block, dict) else {}
        return {"source": source, "index": index, "id": block.get("id"),
                "lesson_type": block.get("lesson_type"), "day": block.get("day"),
                "subject": block.get("subject"), "reason": reason}

    def add(self, source, index, block, *, keep_id):
        if not isinstance(block, dict):
            self.rejected.append(self.entry(source, index, None, "запись не является объектом"))
            return
        lesson_type = str(block.get("lesson_type") or "").strip() or ("group" if not keep_id else "")
        if is_legacy_rental_subject(block.get("subject")) and lesson_type != "rental":
            self.legacy.append(self.entry(source, index, block, "subject «Vermietung» не у rental"))
            return
        if not keep_id:
            if lesson_type != "group":
                self.rejected.append(self.entry(source, index, block, f"в слое групповых тип {lesson_type}"))
                return
            marker = lesson_rules.managed_origin_marker(block)
            if marker:
                self.rejected.append(self.entry(source, index, block, f"групповое с признаком управляемого: {marker}"))
                return
        for field in DATE_FIELDS:
            if block.get(field) and field != f"{lesson_type}_dates":
                self.rejected.append(self.entry(source, index, block, f"{field} у типа {lesson_type}"))
                return
        payload = {key: value for key, value in block.items() if key in _DATA_FIELDS}
        payload["lesson_type"] = lesson_type
        payload["metadata"] = {key: value for key, value in block.items() if key not in _DATA_FIELDS
                               and key not in DERIVED_FIELDS and key not in _LEGACY_SERVICE_FIELDS}
        record, error = prepare_lesson(payload)
        if error:
            self.rejected.append(self.entry(source, index, block, error))
            return
        if keep_id:
            if not isinstance(block.get("id"), str) or not block["id"].strip():
                self.rejected.append(self.entry(source, index, block, "нет id"))
                return
            if record["id"] in self._ids:
                self.rejected.append(self.entry(source, index, block, "повторяющийся id"))
                return
        else:
            record["id"] = str(uuid.uuid4())
        self._ids.add(record["id"])
        self.lessons.append(record)


def _load_json(plan, data, name):
    raw = data.get(name)
    if raw is None:
        return None
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        plan.problems.append(f"{name}: файл не читается ({exc})")
        return None
    if not isinstance(value, dict) or not isinstance(value.get("blocks", []), list):
        plan.problems.append(f"{name}: неожиданная структура")
        return None
    return value


def _columns(plan, html):
    columns, seen = [], set()
    for building, day, room in parse_room_columns(html or ""):
        room = normalize_room_name(room, building)
        if not building or not room or day not in WEB_EDITOR_DAY_SET:
            plan.rejected.append({"source": "schedule.html", "index": None, "id": None, "lesson_type": None,
                                  "day": day, "subject": None, "reason": f"колонка {building}/{day}/{room} неполна"})
            continue
        if (building, day, room) not in seen:
            seen.add((building, day, room))
            columns.append({"building": building, "day": day, "room": room})
    return columns


def _catalog(plan, data):
    catalog, details = {}, {}
    for key in CATALOG_KEYS:
        raw = data.get("spiski:" + key)
        items, duplicates, seen = [], [], set()
        if raw is None:
            plan.warnings.append(f"spiski/{SPISKI_FILE_MAP[key]} нет: справочник {key} пуст")
        else:
            try:
                lines = raw.decode("utf-8").splitlines()
            except UnicodeDecodeError as exc:
                plan.problems.append(f"spiski/{SPISKI_FILE_MAP[key]}: не UTF-8 ({exc})")
                lines = []
            for line in lines:
                item = line.strip()
                if not item:
                    continue
                if item.casefold() in seen:
                    duplicates.append(item)
                    continue
                seen.add(item.casefold())
                items.append(item)
        catalog[key] = items
        details[key] = {"file": SPISKI_FILE_MAP[key], "exists": raw is not None, "items": len(items),
                        "duplicates_ignoring_case": duplicates}
    return catalog, details


def _status_files(plan, data):
    lock = _load_status(plan, data, "lock", plan.warnings)
    restore = _load_status(plan, data, "restore_status", plan.problems)
    editor_lock = {"exists": data.get("lock") is not None, "holder": lock.get("holder"),
                   "last_heartbeat": lock.get("last_heartbeat"), "version": lock.get("version")}
    restore_status = {"exists": data.get("restore_status") is not None,
                      "active": bool(restore.get("active") or restore.get("restore_in_progress")),
                      "recovery_required": bool(restore.get("recovery_required")),
                      "started_by": restore.get("started_by"), "started_at": restore.get("started_at")}
    if editor_lock["holder"]:
        plan.warnings.append(
            f"lock.json: активный держатель {editor_lock['holder']}; миграцию выполняют при остановленном Flask")
    if restore_status["active"] or restore_status["recovery_required"]:
        plan.problems.append("restore_status.json: идёт восстановление или требуется восстановление (recovery_required)")
    return editor_lock, restore_status


def _load_status(plan, data, name, messages):
    raw = data.get(name)
    if raw is None:
        return {}
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        messages.append(f"{name}.json не читается ({exc})")
        return {}
    return value if isinstance(value, dict) else {}


def build_plan(data, *, source_root, today=None):
    """Records, columns, catalogs and the report for one set of source bytes."""
    plan = _Plan(today or date.today())
    base = _load_json(plan, data, "base_schedule") or {}
    individual = _load_json(plan, data, "individual_lessons") or {}
    html = None
    if data.get("schedule_html") is not None:
        try:
            html = data["schedule_html"].decode("utf-8")
        except UnicodeDecodeError as exc:
            plan.problems.append(f"schedule.html не UTF-8 ({exc})")
    html_blocks = list(iter_activity_blocks(html)) if html else []
    published = base.get("published_at") is not None

    if published:
        group_source, group_blocks = "base_schedule.json", base.get("blocks", [])
    else:
        group_source = "schedule.html"
        group_blocks = [block for block in html_blocks if (block["lesson_type"] or "group") == "group"]
        if html is None:
            plan.warnings.append("база не опубликована, а schedule.html нет: групповых занятий не будет")
    managed_source, managed_blocks = "individual_lessons.json", individual.get("blocks", [])
    if not published and individual.get("last_modified") is None and not managed_blocks:
        # The old editor bootstraps a pristine individual layer from the page in this case.
        managed_source = "schedule.html"
        managed_blocks = [block for block in html_blocks if block["lesson_type"] in lesson_rules.MANAGED_TYPES]

    for index, block in enumerate(group_blocks):
        plan.add(group_source, index, block, keep_id=False)
    for index, block in enumerate(managed_blocks):
        plan.add(managed_source, index, block, keep_id=True)
    columns = _columns(plan, html)
    if html is None:
        plan.warnings.append("schedule.html нет: явных колонок не будет")
    catalog, catalog_details = _catalog(plan, data)
    editor_lock, restore_status = _status_files(plan, data)

    report = _report(plan, data, source_root, base, individual, group_source, managed_source, columns,
                     catalog_details, editor_lock, restore_status)
    return {"lessons": plan.lessons, "columns": columns, "catalog": catalog, "report": report}


def _report(plan, data, source_root, base, individual, group_source, managed_source, columns,
            catalog_details, editor_lock, restore_status):
    lessons = plan.lessons
    blocking = list(plan.problems)
    if plan.rejected:
        blocking.append(f"недопустимых записей: {len(plan.rejected)}")
    if plan.legacy:
        blocking.append(f"legacy-признаков: {len(plan.legacy)}")
    grid_start, grid_end = EDITOR_GRID
    return {
        "format": REPORT_FORMAT,
        "source_root": os.path.abspath(source_root),
        "today": plan.today.isoformat(),
        "sources": {
            "files": source_fingerprint(data),
            "base_published_at": base.get("published_at"),
            "base_published_by": base.get("published_by"),
            "individual_last_modified": individual.get("last_modified"),
            "group_source": group_source,
            "managed_source": managed_source,
        },
        "counts": {
            "lessons": len(lessons),
            "by_type": dict(Counter(record["lesson_type"] for record in lessons)),
            "by_building": dict(Counter(record["building"] for record in lessons)),
            "by_day": dict(Counter(record["day"] for record in lessons)),
            "columns": len(columns),
            "columns_by_building": dict(Counter(column["building"] for column in columns)),
            "catalog": {key: details["items"] for key, details in catalog_details.items()},
        },
        "ids": {
            "managed_preserved": [record["id"] for record in lessons if record["lesson_type"] != "group"],
            "group_new_uuid": sum(1 for record in lessons if record["lesson_type"] == "group"),
        },
        "catalog": catalog_details,
        "rejected": plan.rejected,
        "legacy": plan.legacy,
        "expired_trials": [record["id"] for record in lessons
                           if lesson_rules.is_expired_trial(record, plan.today)],
        "outside_editor_grid": [
            {"id": record["id"], "lesson_type": record["lesson_type"], "building": record["building"],
             "day": record["day"], "room": record["room"], "start_time": record["start_time"],
             "end_time": record["end_time"]}
            for record in lessons if record["start_time"] < grid_start or record["end_time"] > grid_end
        ],
        "editor_lock": editor_lock,
        "restore_status": restore_status,
        "warnings": plan.warnings,
        "blocking_reasons": blocking,
        "apply_allowed": not blocking,
    }
