"""Editor page /schedule, built from the database on each request.

The existing HTML generators make the skeleton: buildings, days, room columns and time
rows, without lesson blocks. The snapshot of /api/schedule from the same read of the
database is embedded in the page; static/lesson_render.js draws the lessons from it and
static/schedule_store.js keeps them current by the change feed.
"""
import json
import logging
import sqlite3

from flask import make_response

from gear_xls import access, i18n, schedule_view
from gear_xls.asset_versions import asset_url
from gear_xls.day_constants import WEB_EDITOR_DAYS
from gear_xls.generators.html_coordinator import HTMLCoordinator
from gear_xls.runtime_paths import get_database_path
from gear_xls.storage import repository
from gear_xls.storage.db import StorageError, open_db

logger = logging.getLogger(__name__)

TIME_INTERVAL = 5
# The grid starts not later than 09:00 and ends not earlier than 20:00 and the latest lesson.
GRID_START = 9 * 60
GRID_END = 20 * 60
# External scripts after the embedded modules; lesson_render and schedule_store draw the
# lessons before the search and the room-report focus look at them. Editing:
# individual_ui (dialog helpers), project_ui (project bookings: look, card of a block on a
# right click, booking parts of the dialogs), lesson_gestures (drag, resize), lesson_edit
# (saves); backup_ui: backups and restore in the admin's menu.
# In the head with the texts of the page language: the embedded modules use them on
# DOMContentLoaded, the external scripts when they load.
HEAD_SCRIPTS = ("static/i18n.js",)
PAGE_SCRIPTS = (
    "static/auth_ui.js",
    "js_modules/trial_ui.js",
    "static/individual_ui.js",
    "static/project_ui.js",
    "static/lesson_render.js",
    "static/schedule_store.js",
    "static/lesson_gestures.js",
    "static/lesson_edit.js",
    "static/backup_ui.js",
    "static/schedule_search_ui.js",
    "static/rooms_booking.js",
    "static/rooms_schedule_focus.js",
)


def unavailable_page(lang):
    return (
        f"<!DOCTYPE html><html lang='{i18n.normalize(lang)}'><head><meta charset='utf-8'>"
        f"<title>{i18n.t('schedule.page.title', lang)}</title></head>"
        f"<body><p>{i18n.t('common.database.unavailable', lang)}</p></body></html>"
    )


_coordinator = HTMLCoordinator(time_interval=TIME_INTERVAL)


def _minutes(clock):
    hours, minutes = clock.split(":")
    return int(hours) * 60 + int(minutes)


def grid_bounds(lessons):
    """(start, end) of the time grid in minutes, whole hours covering every lesson."""
    start = min([GRID_START] + [_minutes(item["start_time"]) // 60 * 60 for item in lessons])
    end = max([GRID_END] + [-(-_minutes(item["end_time"]) // 60) * 60 for item in lessons])
    return start, end


def building_structure(columns, grid_start, grid_end):
    """The skeleton input of the generators: rooms of each building and day, no lessons.

    Villa and Kolibri are always shown; a day without columns (a building without rooms)
    keeps one column without a room, as the generated page did.
    """
    rooms = {}
    for column in columns:
        rooms.setdefault(column["building"], {}).setdefault(column["day"], []).append(column["room"])
    names = list(schedule_view.BUILDINGS) + [name for name in rooms if name not in schedule_view.BUILDINGS]
    buildings = {}
    for name in names:
        by_day = {day: rooms.get(name, {}).get(day, []) for day in WEB_EDITOR_DAYS}
        buildings[name] = {
            "_rooms": by_day,
            "_max_cols": {day: len(day_rooms) or 1 for day, day_rooms in by_day.items()},
            "_default_room": "",
            "_grid_start": grid_start,
            "_grid_end": grid_end,
        }
    return buildings


def _script_json(value):
    # "<" never reaches the HTML parser, so the data cannot close the script element.
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")


def render_page(snapshot, user):
    lang = i18n.normalize(user.get("lang"))
    grid_start, grid_end = grid_bounds(snapshot["lessons"])
    html = _coordinator.render_document(
        building_structure(snapshot["columns"], grid_start, grid_end),
        spiski_data=snapshot["catalog"],
        lang=lang,
    )
    head = (
        "<script>\n"
        f"  window.CURRENT_USER = {_script_json(user['login'])};\n"
        f"  window.USER_ROLE = {_script_json(user['role'])};\n"
        f"  window.DISPLAY_NAME = {_script_json(user['display_name'])};\n"
        + access.page_globals(user)
        + i18n.page_globals(lang)
        + "</script>\n"
        + "".join(f'<script src="{asset_url(path)}"></script>\n' for path in HEAD_SCRIPTS)
        + f'<link rel="stylesheet" href="{asset_url("static/nav.css")}">\n'
    )
    body_end = (
        f'<script type="application/json" id="schedgen-initial-data">{_script_json(snapshot)}</script>\n'
        + "".join(f'<script src="{asset_url(path)}"></script>\n' for path in PAGE_SCRIPTS)
    )
    return html.replace("</head>", head + "</head>", 1).replace("</body>", body_end + "</body>", 1)


def schedule_page(user):
    """Response of /schedule: the page of one consistent read of the database, as this user
    is shown it (gear_xls.access)."""
    try:
        with open_db(get_database_path()) as conn:
            snapshot = access.for_user(user).view_payload(
                schedule_view.snapshot(repository.read_state(conn), user["role"]))
    except (StorageError, sqlite3.OperationalError) as exc:
        logger.error("Schedule page unavailable: %s", exc)
        return make_response(unavailable_page(user.get("lang")), 503)
    return make_response(render_page(snapshot, user))
