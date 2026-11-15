"""Conversion of stored lessons into project bookings (gear_xls/scripts/convert_to_project.py).

The API never turns a lesson into a booking (lesson_rules.type_change_error keeps that rule);
this transaction is the one way, for a closed copy of the database and a plan the user
confirmed. A converted lesson keeps its id, time, room, subject, teacher, students and
metadata; it becomes lesson_type "project" of the plan's project with an empty comment and
no color of its own. Its dates: a trial's trial_dates, a rental's rental_dates, otherwise
none (weekly). Each conversion is one journal row "update" by MIGRATION_AUTHOR.
"""
from dataclasses import dataclass, field
from datetime import date

from gear_xls import lesson_rules
from gear_xls.storage import repository
from gear_xls.storage.db import write_transaction
from gear_xls.storage.records import lesson_to_row, prepare_lesson

MIGRATION_AUTHOR = "migration"
CONVERTIBLE_TYPES = lesson_rules.MANAGED_TYPES - {"project"}
# Reasons of a skipped entry.
MISSING, CONVERTED, NOT_CONVERTIBLE, CHANGED, RULES = "missing", "converted", "type", "changed", "rules"


@dataclass
class Conversion:
    converted: list = field(default_factory=list)  # the new records
    skipped: list = field(default_factory=list)  # {"id", "reason", "current", "error"}
    data_version: int = 0


def booking_of(current, project):
    """The booking a stored lesson becomes (without version)."""
    record = {key: value for key, value in current.items() if key not in ("version", "trial_dates", "rental_dates")}
    dates_field = {"trial": "trial_dates", "rental": "rental_dates"}.get(current["lesson_type"])
    record.update(lesson_type="project", project=project, comment="", color=None,
                  rental_dates=list(current.get(dates_field) or []) if dates_field else [])
    return record


def _skip(reason, entry, current=None, error=None):
    return {"id": entry["id"], "reason": reason, "current": current, "error": error}


def convert_to_project(conn, entries, *, today=None, author=MIGRATION_AUTHOR):
    """entries: [{"id", "version", "project"}] of a confirmed plan; one write transaction.

    A lesson is converted only when it still has the version of the plan; otherwise, or
    when it is already a booking of that project, of another type or against the rules of
    bookings, the entry is skipped with its reason. A second run of the same plan skips all.
    """
    today = today or date.today()
    result = Conversion()
    with write_transaction(conn):
        for entry in entries:
            current = repository._get_lesson(conn, entry["id"])
            if current is None:
                result.skipped.append(_skip(MISSING, entry))
                continue
            if current["lesson_type"] == "project" and current.get("project") == entry["project"]:
                result.skipped.append(_skip(CONVERTED, entry, current))
                continue
            if current["lesson_type"] not in CONVERTIBLE_TYPES:
                result.skipped.append(_skip(NOT_CONVERTIBLE, entry, current))
                continue
            if current["version"] != entry["version"]:
                result.skipped.append(_skip(CHANGED, entry, current))
                continue
            record, error = prepare_lesson(booking_of(current, entry["project"]))
            error = error or lesson_rules.expired_error(record, today)
            if error:
                result.skipped.append(_skip(RULES, entry, current, error))
                continue
            record["version"] = current["version"] + 1
            conn.execute(repository._UPDATE_LESSON, dict(lesson_to_row(record), version=record["version"]))
            repository._log(conn, author, "update", "lesson", record["id"], lesson_type="project",
                            before=current, after=record)
            result.converted.append(record)
        result.data_version = repository._data_version(conn)
    return result
