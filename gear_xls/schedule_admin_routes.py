"""Admin operations on the schedule as a whole: the Excel export and «Новое расписание».

The export builds the workbook on the server from one read of the database
(gear_xls.excel_db_export); nothing comes from the browser. «Новое расписание» replaces
the group lessons in one transaction with a safety backup (gear_xls.group_replacement);
the other pages reload the data by the new epoch. The answers are in the language of the
session (gear_xls/i18n/api.json).
"""
import logging
import os

from flask import Blueprint, jsonify, request, send_file

from gear_xls import backup_manager, group_replacement, i18n
from gear_xls.auth import current_user, login_required, role_required

logger = logging.getLogger(__name__)
bp = Blueprint("schedule_admin", __name__)

XLSX_MIMETYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _error(code, message, status):
    return jsonify({"ok": False, "code": code, "error": message}), status


def _text(key, **params):
    return i18n.t(key, i18n.session_lang(), **params)


def _author():
    user = current_user()
    return user["login"], user.get("display_name") or user["login"]


@bp.route("/export_to_excel", methods=["POST"])
@login_required
@role_required("admin")
def export_to_excel():
    # pandas and openpyxl are loaded on the first export, not at the start of the server.
    from gear_xls import excel_db_export

    try:
        export = excel_db_export.export_workbook(author=current_user()["login"])
    except excel_db_export.ExportError as exc:
        return _error("EXPORT_FAILED", str(exc), 400)
    return send_file(export.path, as_attachment=True, download_name=os.path.basename(export.path),
                     mimetype=XLSX_MIMETYPE)


@bp.route("/api/schedule/new", methods=["POST"])
@login_required
@role_required("admin")
def new_schedule():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("confirm") is not True:
        return _error("CONFIRM_REQUIRED", _text("api.new_schedule.confirm_required"), 400)
    try:
        answer = group_replacement.new_schedule(*_author())
    except backup_manager.BackupError as exc:
        return _error("SAFETY_BACKUP_FAILED", _text("api.backup.safety_failed", reason=exc.message), 500)
    return jsonify({"ok": True, **answer})
