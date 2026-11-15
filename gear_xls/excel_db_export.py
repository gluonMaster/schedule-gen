"""Export of the schedule database to the workbook of the former web export.

The workbook is the one the browser export made (gear_xls.excel_exporter): the Schedule
sheet A–K with Russian headers and the service columns L–P, the very hidden
__schedule_sync sheet with format_version 1. The provenance goes into the existing keys,
so reader.py, Modul1.bas and output_utils.py carry it unchanged up to the optimizer result:
- source_base_revision = "db:<epoch>:<seq of the last change of group lessons>";
- source_individual_revision = the same of the managed lessons;
- snapshot_scope = full.
Button 3 (gear_xls.excel_db_import) compares it with the database. Used by the admin's
"Экспорт в Excel" (/export_to_excel) and by GUI button 7.0. Expired trials are removed
first, then one read of the database gives the rows and the provenance. The messages of
ExportError are in the language of the request's session, Russian for the GUI.
"""
import logging
from dataclasses import dataclass, field

from gear_xls import excel_exporter, i18n, schedule_view
from gear_xls.day_constants import DAY_TO_WEEKDAY
from gear_xls.runtime_paths import get_database_path, get_excel_exports_dir
from gear_xls.schedule_exchange import ScheduleExchangeError
from gear_xls.storage import repository
from gear_xls.storage.db import open_db

logger = logging.getLogger(__name__)


class ExportError(RuntimeError):
    """No workbook was made; the message is for the user."""


@dataclass
class Export:
    path: str
    lessons: int
    sync_metadata: dict
    removed_trials: list = field(default_factory=list)


def _t(key, **params):
    return i18n.t(key, i18n.session_lang(), **params)


def _minutes(clock):
    hours, minutes = clock.split(":")
    return int(hours) * 60 + int(minutes)


def export_row(lesson):
    """A database lesson as the row the browser sent to the former export.

    Group rows carry no block_id (their id stays in the database), managed rows their id.
    A project booking is a rental row (the workbook, Modul1 and the optimizer know rentals as
    fixed room bookings): its dates in rental_dates, the project key in block_metadata.project;
    the comment stays in the database.
    """
    managed = lesson["lesson_type"] != "group"
    booking = lesson["lesson_type"] == "project"
    metadata = dict(lesson["metadata"], project=lesson["project"]) if booking else lesson["metadata"]
    return {
        "subject": lesson["subject"], "students": lesson["students"], "teacher": lesson["teacher"],
        "room": lesson["room"], "room_display": lesson["room"], "building": lesson["building"],
        "day": lesson["day"], "start_time": lesson["start_time"], "end_time": lesson["end_time"],
        "duration": _minutes(lesson["end_time"]) - _minutes(lesson["start_time"]),
        "color": lesson["color"] or "",
        "lesson_type": "rental" if booking else lesson["lesson_type"],
        "trial_dates": lesson.get("trial_dates") or [],
        "rental_dates": lesson.get("rental_dates") or [],
        "block_id": lesson["id"] if managed else "",
        "source_layer": "individual" if managed else "base",
        "block_metadata": metadata,
    }


def _row_order(lesson):
    buildings = schedule_view.BUILDINGS
    building = buildings.index(lesson["building"]) if lesson["building"] in buildings else len(buildings)
    return (building, DAY_TO_WEEKDAY.get(lesson["day"], 9), lesson["start_time"],
            schedule_view.natural_key(lesson["room"]), lesson["subject"], lesson["id"])


def sync_metadata(state):
    return {
        "format_version": 1,
        "source_base_revision": state["group_revision"],
        "source_individual_revision": state["managed_revision"],
        "snapshot_scope": "full",
    }


def export_workbook(*, author, project_root=None, today=None):
    """A new workbook in gear_xls/excel_exports from one read of the database."""
    with open_db(get_database_path(project_root)) as conn:
        removed = repository.prune_expired_trials(conn, today=today or schedule_view.local_today()).value or []
        state = repository.read_export_state(conn)
    lessons = sorted(state["lessons"], key=_row_order)
    if not lessons:
        raise ExportError(_t("api.export.empty"))
    metadata = sync_metadata(state)
    try:
        path = excel_exporter.process_schedule_export_request(
            [export_row(lesson) for lesson in lessons], get_excel_exports_dir(project_root), sync_metadata=metadata)
    except (excel_exporter.ExcelExportValidationError, ScheduleExchangeError) as exc:
        raise ExportError(_t("api.export.invalid", error=exc)) from exc
    if not path:
        raise ExportError(_t("api.export.failed"))
    logger.info("Excel export from the database by %s: %s lessons, %s, %s", author, len(lessons),
                metadata["source_base_revision"], path)
    return Export(path, len(lessons), metadata, removed)
