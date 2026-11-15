"""Writing a database snapshot back to the former JSON and spiski files.

A rollback tool for the previous code, not a permanent sync. The files
are laid out as in a project root under the output directory:
gear_xls/schedule_state/base_schedule.json (published group lessons),
gear_xls/schedule_state/individual_lessons.json (managed lessons with ids) and
spiski/*.txt.
"""
import json
import os

from gear_xls.runtime_paths import SPISKI_FILE_MAP
from gear_xls.storage.db import utc_now
from gear_xls.storage.schema import CATALOG_KEYS
from gear_xls.time_utils import time_to_minutes

GRID_START_MINUTES = 9 * 60
TIME_INTERVAL = 5
EXPORT_AUTHOR = "export-legacy"
BASE_FILE = "gear_xls/schedule_state/base_schedule.json"
INDIVIDUAL_FILE = "gear_xls/schedule_state/individual_lessons.json"


def grid_rows(start_time, end_time):
    """start_row and row_span as the editor generator computes them (from 09:00, 5-minute rows)."""
    start, end = time_to_minutes(start_time), time_to_minutes(end_time)
    return max(0, (start - GRID_START_MINUTES) // TIME_INTERVAL), max(1, (end - start) // TIME_INTERVAL)


def group_block(record):
    """A block of the former base publication; metadata fields come back as block fields."""
    block = dict(record.get("metadata") or {})
    block.update({
        "subject": record["subject"],
        "students": record["students"],
        "teacher": record["teacher"],
        "room": record["room"],
        "room_display": record["room"],
        "building": record["building"],
        "day": record["day"],
        "start_time": record["start_time"],
        "end_time": record["end_time"],
        "duration": time_to_minutes(record["end_time"]) - time_to_minutes(record["start_time"]),
    })
    if record.get("color"):
        block["color"] = record["color"]
    block["lesson_type"] = "group"
    return block


def managed_block(record):
    """A block of the former individual_lessons.json; col_index is positional and left out."""
    start_row, row_span = grid_rows(record["start_time"], record["end_time"])
    block = dict(record.get("metadata") or {})
    block.update({field: record[field] for field in (
        "building", "day", "room", "subject", "teacher", "students", "lesson_type", "start_time", "end_time")})
    block.update(start_row=start_row, row_span=row_span)
    if record.get("color"):
        block["color"] = record["color"]
    for field in ("trial_dates", "rental_dates"):
        if field in record:
            block[field] = list(record[field])
    if record["lesson_type"] == "project":
        # The former files know no project bookings: the closest is a rental of the same room.
        block["lesson_type"] = "rental"
    block["id"] = record["id"]
    return block


def legacy_files(state, *, now=None):
    """{relative path: bytes} of the former files for one read_state() snapshot."""
    now = now or utc_now()
    groups = [group_block(record) for record in state["lessons"] if record["lesson_type"] == "group"]
    managed = [managed_block(record) for record in state["lessons"] if record["lesson_type"] != "group"]
    files = {
        BASE_FILE: _json_bytes({"published_at": now, "published_by": EXPORT_AUTHOR, "blocks": groups}),
        INDIVIDUAL_FILE: _json_bytes({"last_modified": now, "blocks": managed}),
    }
    for key in CATALOG_KEYS:
        items = state["catalog"].get(key, [])
        files["spiski/" + SPISKI_FILE_MAP[key]] = ("\n".join(items) + "\n" if items else "").encode("utf-8")
    return files


def _json_bytes(payload):
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def export_legacy(state, out_dir, *, now=None):
    """Write the former files into a new or empty out_dir; returns the written relative paths."""
    if os.path.exists(out_dir) and (not os.path.isdir(out_dir) or os.listdir(out_dir)):
        raise FileExistsError(f"Каталог выгрузки не пуст: {out_dir}")
    files = legacy_files(state, now=now)
    for relative, data in files.items():
        path = os.path.join(out_dir, *relative.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "xb") as target:
            target.write(data)
    return sorted(files)
