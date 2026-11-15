"""Backups and restore of the schedule database for the admin (/api/backups*).

Nothing here stops the other users: a backup is a snapshot of the database, a restore
is one transaction that raises the epoch (gear_xls.restore_manager). The answers are in the
language of the session (gear_xls/i18n/api.json).
"""
import logging
import os
import sqlite3

from flask import Blueprint, jsonify, request, send_file

from gear_xls import backup_manager, i18n, restore_manager
from gear_xls.auth import current_user, login_required, role_required
from gear_xls.storage.db import StorageError

logger = logging.getLogger(__name__)
bp = Blueprint("backups", __name__)


def _error(code, message, status, **extra):
    return jsonify({"ok": False, "code": code, "error": message, **extra}), status


def _text(key):
    return i18n.t(key, i18n.session_lang())


def _author():
    user = current_user()
    return user["login"], user.get("display_name") or user["login"]


def _summary(backup):
    keys = ("id", "filename", "backup_kind", "project_root_matches", "download_url")
    return {key: backup[key] for key in keys}


@bp.route("/api/backups", methods=["GET"])
@login_required
@role_required("admin")
def list_backups():
    return jsonify({"ok": True, "backups": backup_manager.list_backups()})


@bp.route("/api/backups", methods=["POST"])
@login_required
@role_required("admin")
def create_backup():
    data = request.get_json(silent=True)
    comment = data.get("comment", "") if isinstance(data, dict) else ""
    try:
        backup = backup_manager.create_backup(*_author(), comment=comment, backup_kind="manual")
    except backup_manager.BackupError as exc:
        return _error(exc.code, exc.message, exc.status_code)
    return jsonify({"ok": True, "backup": _summary(backup)})


@bp.route("/api/backups/upload", methods=["POST"])
@login_required
@role_required("admin")
def upload_backup():
    uploaded = request.files.get("file")
    try:
        backup = backup_manager.store_uploaded_backup(
            uploaded.stream if uploaded is not None else None, uploaded.filename if uploaded is not None else "",
            *_author())
    except backup_manager.BackupError as exc:
        return _error(exc.code, exc.message, exc.status_code)
    warnings = ["PROJECT_ROOT_MISMATCH"] if backup["project_root_matches"] is False else []
    return jsonify({"ok": True, "backup": _summary(backup), "warnings": warnings})


@bp.route("/api/backups/<backup_id>/download", methods=["GET"])
@login_required
@role_required("admin")
def download_backup(backup_id):
    try:
        path = backup_manager.get_backup_path(backup_id)
    except backup_manager.BackupError as exc:
        return _error(exc.code, exc.message, exc.status_code)
    if not os.path.isfile(path):
        return _error("BACKUP_NOT_FOUND", _text("api.backup.not_found"), 404)
    return send_file(path, as_attachment=True, download_name=os.path.basename(path), mimetype="application/zip")


@bp.route("/api/backups/<backup_id>/restore", methods=["POST"])
@login_required
@role_required("admin")
def restore_backup(backup_id):
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    if data.get("confirm") is not True:
        return _error("CONFIRM_REQUIRED", _text("api.restore.confirm_required"), 400)
    try:
        result = restore_manager.restore_backup(
            backup_id, *_author(), allow_foreign_project=data.get("allow_foreign_project") is True)
    except restore_manager.RestoreError as exc:
        return _error(exc.code, exc.message, exc.status_code, **exc.payload)
    except (StorageError, sqlite3.OperationalError):
        raise  # 503 of the API's database handlers
    except Exception:
        logger.exception("Restore from %s failed", backup_id)
        return _error("RESTORE_FAILED", _text("api.restore.failed"), 500)
    return jsonify(result)
