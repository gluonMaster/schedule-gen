"""JSON API of the schedule editor on the SQLite database (gear_xls.storage).

Every request opens its own connection. Each change is one repository transaction
that checks the epoch, the record version and the layer of the record (its lesson type
and, for a project booking, its project; gear_xls.access) before and after the change.
Conflicts of the schedule are computed here, by gear_xls.schedule_conflicts; a save with
conflicts is stored and the author gets them in the answer. Only the roles of
lesson_rules.STRICT_BOOKING_ROLES are refused instead (ROOM_OCCUPIED) when their save
would create a new overlap. Answers to the roles of lesson_rules.HIDE_STUDENTS_ROLES carry
no names of pupils.
"""
import logging
import sqlite3
from datetime import timedelta

from flask import Blueprint, jsonify, make_response, request

from gear_xls import access as access_rules
from gear_xls import backup_manager, i18n, lesson_rules, presence, projects, schedule_conflicts, schedule_view
from gear_xls.api_messages import COLUMN_REFUSALS, refusal, validation_message
from gear_xls.auth import current_user, login_required
from gear_xls.lesson_type_utils import infer_regular_type_from_subject
from gear_xls.runtime_paths import get_database_path
from gear_xls.schedule_view import room_columns, sorted_catalog
from gear_xls.services.color_service import ColorService
from gear_xls.storage import repository
from gear_xls.storage.db import StorageError, open_db

logger = logging.getLogger(__name__)
bp = Blueprint("schedule_api", __name__)

TRIAL_CLEANUP_INTERVAL = timedelta(minutes=5)
CONVERT_ROLES = frozenset({"admin", "editor"})
WRITE_METHODS = frozenset({"POST", "PATCH", "DELETE"})
MAX_CATALOG_VALUE_LENGTH = 200
_STATUS = {
    repository.VALIDATION: 400,
    repository.FORBIDDEN: 403,
    repository.NOT_FOUND: 404,
    repository.VERSION_CONFLICT: 409,
    repository.EPOCH_CHANGED: 409,
    repository.COLUMN_CHANGED: 409,
    repository.ROOM_OCCUPIED: 409,
}


def _db():
    return open_db(get_database_path())


def _today():
    return schedule_view.local_today()


def _error(code, message, status, **extra):
    return jsonify({"ok": False, "code": code, "error": message, **extra}), status


def _text(key, **params):
    """A text of the answers in the language of the session (gear_xls/i18n/api.json)."""
    return i18n.t(key, i18n.session_lang(), **params)


def _bad_request(message):
    return _error("VALIDATION_ERROR", message, 400)


def _forbidden():
    return _error("FORBIDDEN", refusal("FORBIDDEN", i18n.session_lang()), 403)


def _refused(result, viewer, messages=None):
    """Error response of a refused repository write: current state and its last author if known."""
    if result.error == repository.VALIDATION:
        return _error("VALIDATION_ERROR", validation_message(result.message, i18n.session_lang()), 400,
                      detail=result.message)
    extra = {}
    if result.current is not None:
        extra["current"] = viewer.view_current(result.current)
    if result.details is not None:
        extra["conflicts"] = result.details
    if result.changed_by:
        extra.update(changed_by=result.changed_by, changed_at=result.changed_at)
    message = refusal(result.error, i18n.session_lang(), messages)
    return _error(result.error, message, _STATUS[result.error], **extra)


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _query_int(name):
    try:
        return int(request.args.get(name, ""))
    except ValueError:
        return None


def _viewer():
    """The rights and the view of the session user (gear_xls.access)."""
    return access_rules.for_user(current_user())


def _write_request(*required):
    """(access, body, epoch, None) for a write of a user who may change something,
    else (..., error response)."""
    viewer = _viewer()
    if not viewer.can_edit:
        return None, None, None, _forbidden()
    data = _body()
    epoch = _int(data.get("epoch")) if data is not None else None
    if data is None or epoch is None:
        return None, None, None, _bad_request(_text("api.request.epoch_missing"))
    for name in required:
        if name not in data:
            return None, None, None, _bad_request(_text("api.request.field_missing", name=name))
    return viewer, data, epoch, None


def _saved_lesson(conn, result, viewer):
    lessons = repository.read_state(conn)["lessons"]
    return jsonify({
        "ok": True,
        "lesson": viewer.view_lesson(result.value),
        "data_version": result.data_version,
        "conflicts_for_lesson": schedule_conflicts.conflicts_for(result.value, lessons, _today()),
    })


def _other_ids(conflicts, own_id):
    return {lesson_id for conflict in conflicts for lesson_id in conflict["ids"] if lesson_id != own_id}


def _occupancy(viewer):
    """The check of repository writes for STRICT_BOOKING_ROLES, None for the other roles.

    A save is refused when the new state overlaps a lesson the stored state did not overlap;
    an overlap that already existed (made by somebody else) does not block, e.g., a comment.
    The answer of a refusal lists all overlaps of the new state.
    """
    if viewer.role not in lesson_rules.STRICT_BOOKING_ROLES:
        return None
    today = _today()

    def new_overlaps(lessons, before, after):
        found = schedule_conflicts.conflicts_for(after, lessons, today)
        known = _other_ids(schedule_conflicts.conflicts_for(before, lessons, today), before["id"]) if before else set()
        return found if _other_ids(found, after["id"]) - known else None

    return new_overlaps


def _unknown_project(key):
    """The refusal of a booking for a project missing in projects.json, or None."""
    if not isinstance(key, str) or not key.strip() or key.strip() in projects.project_keys():
        return None
    return _error("UNKNOWN_PROJECT", _text("api.request.unknown_project", project=key.strip()), 400)


def _cleanup_trials_if_due(conn):
    try:
        if not repository.trial_cleanup_due(conn, TRIAL_CLEANUP_INTERVAL):
            return
        result = repository.prune_expired_trials(conn, today=_today(), min_interval=TRIAL_CLEANUP_INTERVAL)
    except sqlite3.OperationalError as exc:
        logger.warning("Expired trial cleanup postponed: %s", exc)
        return
    if result.value:
        logger.info("Expired trial lessons and dated project bookings removed: %s", ", ".join(result.value))


@bp.before_request
def make_daily_backup():
    """The first change or feed poll of a day makes the automatic backup of that day."""
    if request.method not in WRITE_METHODS and request.endpoint != "schedule_api.get_changes":
        return
    if current_user()["login"] is None:
        return
    try:
        backup_manager.ensure_daily_backup(_today())
    except Exception:  # the request goes on; the next try is in a few minutes
        logger.exception("Daily automatic backup failed")


# --- Reading ----------------------------------------------------------------------

@bp.route("/api/schedule")
@login_required
def get_schedule():
    with _db() as conn:
        state = repository.read_state(conn)
    snapshot = schedule_view.snapshot(state, current_user()["role"])
    return jsonify({"ok": True, **_viewer().view_payload(snapshot)})


@bp.route("/api/changes")
@login_required
def get_changes():
    since, epoch = _query_int("since"), _query_int("epoch")
    if since is None or epoch is None or since < 0:
        return _bad_request(_text("api.request.feed_params"))
    user = current_user()
    presence.touch(user["login"], user["display_name"], user["role"], request.args.get("editing") == "1")
    with _db() as conn:
        _cleanup_trials_if_due(conn)
        feed = repository.read_feed(conn, since)
    payload = {
        "ok": True, "epoch": feed["epoch"], "data_version": feed["data_version"], "reload_required": False,
        "lessons": [], "deleted_ids": [], "deleted_columns": [], "columns": None, "catalog": None,
        "conflicts": None, "presence": presence.active(),
        # A publication changes no data, so the admin gets its mark with every answer.
        "last_publication": schedule_view.publication_view(
            feed["last_publication"], feed["data_version"], user["role"]),
    }
    if feed["epoch"] != epoch or since > feed["data_version"]:
        payload["reload_required"] = True
        return jsonify(payload)
    state = feed["state"]
    if state is not None:
        payload.update(lessons=feed["lessons"], deleted_ids=feed["deleted_ids"],
                       deleted_columns=feed["deleted_columns"])
        # Lesson rooms are columns too, so a lesson change can change the columns.
        if feed["lessons"] or feed["deleted_ids"] or feed["columns_changed"]:
            payload["columns"] = room_columns(state["lessons"], state["columns"])
        if feed["catalog_changed"]:
            payload["catalog"] = sorted_catalog(state["catalog"])
        payload["conflicts"] = schedule_conflicts.find_conflicts(state["lessons"], _today())
    return jsonify(access_rules.for_user(user).view_payload(payload))


# --- Lessons ----------------------------------------------------------------------

def _with_group_color(lesson):
    """A new group lesson without a color gets the color of its group."""
    if str(lesson.get("lesson_type") or "").strip() != "group" or lesson.get("color"):
        return lesson
    return {**lesson, "color": ColorService.get_color_for_group(str(lesson.get("students") or "").strip())}


@bp.route("/api/lessons", methods=["POST"])
@login_required
def create_lesson():
    viewer, data, epoch, error = _write_request("lesson")
    if error:
        return error
    lesson = data["lesson"]
    if not isinstance(lesson, dict):
        return _bad_request(_text("api.request.not_object", name="lesson"))
    if lesson.get("lesson_type") == "project":
        refusal = _unknown_project(lesson.get("project"))
        if refusal:
            return refusal
    with _db() as conn:
        result = repository.create_lesson(
            conn, _with_group_color(lesson), author=current_user()["login"], epoch=epoch,
            today=_today(), allowed=viewer, occupancy=_occupancy(viewer))
        return _saved_lesson(conn, result, viewer) if result.ok else _refused(result, viewer)


@bp.route("/api/lessons/<lesson_id>", methods=["PATCH"])
@login_required
def update_lesson(lesson_id):
    viewer, data, epoch, error = _write_request("expected_version", "changes")
    if error:
        return error
    changes = data["changes"]
    if not isinstance(changes, dict):
        return _bad_request(_text("api.request.not_object", name="changes"))
    refusal = _unknown_project(changes.get("project"))  # a booking moves only to a known project
    if refusal:
        return refusal
    with _db() as conn:
        result = repository.update_lesson(
            conn, lesson_id, changes, expected_version=_int(data["expected_version"]),
            author=current_user()["login"], epoch=epoch, today=_today(), allowed=viewer,
            occupancy=_occupancy(viewer))
        return _saved_lesson(conn, result, viewer) if result.ok else _refused(result, viewer)


@bp.route("/api/lessons/<lesson_id>", methods=["DELETE"])
@login_required
def delete_lesson(lesson_id):
    viewer, data, epoch, error = _write_request("expected_version")
    if error:
        return error
    with _db() as conn:
        result = repository.delete_lesson(
            conn, lesson_id, expected_version=_int(data["expected_version"]),
            author=current_user()["login"], epoch=epoch, allowed=viewer)
    if not result.ok:
        return _refused(result, viewer)
    return jsonify({"ok": True, "deleted_id": lesson_id, "data_version": result.data_version})


@bp.route("/api/lessons/<lesson_id>/convert", methods=["POST"])
@login_required
def convert_trial(lesson_id):
    """Trial -> individual / nachhilfe by its subject; Sunday stays a validation error."""
    viewer, data, epoch, error = _write_request("expected_version")
    if error:
        return error
    if current_user()["role"] not in CONVERT_ROLES:
        return _forbidden()
    expected_version = _int(data["expected_version"])
    with _db() as conn:
        current = repository.get_lesson(conn, lesson_id)
        # Another version is answered by update_lesson (VERSION_CONFLICT / NOT_FOUND).
        if current is not None and current["version"] == expected_version and current["lesson_type"] != "trial":
            return _error("NOT_TRIAL", _text("api.request.not_trial"), 400)
        target = infer_regular_type_from_subject(current["subject"] if current else "")
        result = repository.update_lesson(
            conn, lesson_id, {"lesson_type": target}, expected_version=expected_version,
            author=current_user()["login"], epoch=epoch, today=_today(), allowed=viewer)
        return _saved_lesson(conn, result, viewer) if result.ok else _refused(result, viewer)


# --- Columns ----------------------------------------------------------------------

def _column_place(data):
    return tuple(str(data.get(name) or "") for name in ("building", "day", "room"))


@bp.route("/api/columns", methods=["POST"])
@login_required
def add_column():
    viewer, data, epoch, error = _write_request()
    if error:
        return error
    with _db() as conn:
        result = repository.add_column(conn, *_column_place(data), author=current_user()["login"], epoch=epoch)
    if not result.ok:
        return _refused(result, viewer)
    return jsonify({"ok": True, **result.value, "data_version": result.data_version})


@bp.route("/api/columns", methods=["DELETE"])
@login_required
def delete_column():
    viewer, data, epoch, error = _write_request("expected_lessons")
    if error:
        return error
    if not isinstance(data["expected_lessons"], list):
        return _bad_request(_text("api.request.expected_lessons"))
    with _db() as conn:
        result = repository.delete_column(
            conn, *_column_place(data), expected_lessons=data["expected_lessons"],
            author=current_user()["login"], epoch=epoch, allowed=viewer)
    if not result.ok:
        return _refused(result, viewer, COLUMN_REFUSALS)
    return jsonify({"ok": True, **result.value, "data_version": result.data_version})


# --- Catalogs (former spiski files; URL, body and answers as before) ----------------

@bp.route("/api/spiski/add", methods=["POST"])
@login_required
def add_spiski_item():
    # Bookings never fill the catalogs, so the roles of bookings only add nothing.
    if current_user()["role"] not in lesson_rules.CATALOG_ROLES:
        return jsonify({"error": "Forbidden", "code": "FORBIDDEN"}), 403
    data = _body() or {}
    key = str(data.get("key") or "").strip()
    value = str(data.get("value") or "").strip()
    if not key or not value:
        return jsonify({"error": "key and value are required"}), 400
    if len(value) > MAX_CATALOG_VALUE_LENGTH:
        return jsonify({"error": "value too long"}), 400
    if "\n" in value or "\r" in value:
        return jsonify({"error": "value must be a single line"}), 400
    with _db() as conn:
        result = repository.add_catalog_item(conn, key, value, author=current_user()["login"])
    if not result.ok:
        return jsonify({"error": f"Unknown spiski key: {key}"}), 400
    if not result.value["added"]:
        return jsonify({"ok": True, "added": False, "reason": "already_exists"})
    return jsonify({"ok": True, "added": True})


@bp.route("/api/spiski/add", methods=["OPTIONS"])
def add_spiski_item_options():
    response = make_response("", 200)
    response.headers.add("Access-Control-Allow-Origin", "*")
    response.headers.add("Access-Control-Allow-Headers", "Content-Type")
    response.headers.add("Access-Control-Allow-Methods", "POST, OPTIONS")
    return response


# --- Database errors of any route -----------------------------------------------------

@bp.app_errorhandler(StorageError)
def database_missing(exc):
    logger.error("Schedule database unavailable: %s", exc)
    return _error("DATABASE_UNAVAILABLE", _text("common.database.unavailable"), 503)


@bp.app_errorhandler(sqlite3.OperationalError)
def database_busy(exc):
    logger.exception("Schedule database operation failed")
    return _error("DATABASE_BUSY", _text("api.database.busy"), 503)
