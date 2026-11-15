"""Stored form of a lesson and its conversion to and from database rows.

A lesson record is a dict with the fields of LESSON_FIELDS, trial_dates only for
trial, rental_dates only for rental and project bookings (their booking dates),
project and comment only for project bookings, metadata (other fields of the former
block_metadata) and version.
"""
import json

from gear_xls import lesson_rules
from gear_xls.room_name_utils import normalize_room_name

LESSON_FIELDS = ("id", "lesson_type", "building", "day", "room", "start_time", "end_time",
                 "subject", "teacher", "students", "color")
DATE_FIELDS = ("trial_dates", "rental_dates")
PROJECT_FIELDS = lesson_rules.PROJECT_FIELDS
# Grid values the editor derives from time and room; never stored.
DERIVED_FIELDS = frozenset({"start_row", "row_span", "col_index", "duration", "room_display"})
_ACCEPTED_FIELDS = (frozenset(LESSON_FIELDS) | frozenset(DATE_FIELDS) | frozenset(PROJECT_FIELDS)
                    | {"metadata", "version"})


def prepare_lesson(data):
    """(record without version, None) or (None, error text) for a lesson payload.

    Strings are stripped, the room loses a redundant building prefix, the color
    becomes #rrggbb and the record passes lesson_rules.validate_lesson. Derived grid
    fields are ignored; any other unknown field is an error.
    """
    if not isinstance(data, dict):
        return None, "lesson must be an object"
    unknown = sorted(key for key in data if key not in _ACCEPTED_FIELDS and key not in DERIVED_FIELDS)
    if unknown:
        return None, f"unknown field: {unknown[0]}"
    block = lesson_rules.normalize_text_fields(
        {key: value for key, value in data.items() if key not in DERIVED_FIELDS and key != "version"})
    for field in lesson_rules.OPTIONAL_TEXT_FIELDS:
        if block.get(field) is None:
            block[field] = ""
    if isinstance(block.get("room"), str):
        block["room"] = normalize_room_name(block["room"], block.get("building"))
    try:
        block["color"] = lesson_rules.normalize_color(block.get("color"))
    except ValueError:
        return None, "color invalid"
    metadata = block.get("metadata")
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        return None, "metadata must be an object"
    error = lesson_rules.validate_lesson(block)
    if error:
        return None, error
    record = {field: block.get(field) for field in LESSON_FIELDS}
    for field in DATE_FIELDS:
        if field in block:
            record[field] = block[field]
    if record["lesson_type"] == "project":
        record["project"] = block["project"]
        record["comment"] = block["comment"]
    record["metadata"] = metadata
    return record, None


def lesson_to_row(record):
    """Column values for INSERT/UPDATE of lessons (without version)."""
    row = {field: record.get(field) for field in LESSON_FIELDS}
    for field in DATE_FIELDS:
        row[field] = json.dumps(record[field], ensure_ascii=False) if field in record else None
    is_project = record.get("lesson_type") == "project"
    row["project"] = record.get("project") if is_project else None
    row["comment"] = (record.get("comment") or "") if is_project else ""
    row["metadata"] = json.dumps(record.get("metadata") or {}, ensure_ascii=False, sort_keys=True)
    return row


def lesson_from_row(row):
    """The record of a row; rows of a schema before v3 (backups) have no project columns."""
    record = {field: row[field] for field in LESSON_FIELDS}
    for field in DATE_FIELDS:
        if row[field] is not None:
            record[field] = json.loads(row[field])
    if "project" in row.keys() and row["project"] is not None:
        record["project"] = row["project"]
        record["comment"] = row["comment"]
    record["metadata"] = json.loads(row["metadata"])
    record["version"] = row["version"]
    return record
