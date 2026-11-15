"""Restore of the schedule database from a backup of format v2.

The archive and its database are checked completely before anything is written. Then
one write transaction (repository.replace_dataset): a safety backup of exactly the
state being replaced, taken while the transaction holds the write lock, so no other
write comes between; the replacement of lessons, columns and catalogs; one journal row
and epoch + 1. Other users keep working: their pages see the new epoch in the change
feed and reload the data, a write with the old epoch gets 409. A failure at any point
rolls the transaction back and leaves the database as it was. Messages and the comment of
the safety backup are in the language of the request's session (gear_xls/i18n/api.json).
"""
from __future__ import annotations

import logging
from typing import Any

from gear_xls import backup_manager, i18n
from gear_xls.runtime_paths import get_database_path, get_project_root_id
from gear_xls.storage import repository
from gear_xls.storage.db import open_db

logger = logging.getLogger(__name__)

RESTORE_REASON = "restore"


def _t(key: str, **params: Any) -> str:
    return i18n.t(key, i18n.session_lang(), **params)


class RestoreError(RuntimeError):
    def __init__(self, message: str, code: str = "RESTORE_ERROR", status_code: int = 400, *,
                 payload: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.payload = payload or {}


def restore_backup(backup_id: str, login: str, display_name: str, allow_foreign_project: bool = False, *,
                   project_root: str | None = None) -> dict[str, Any]:
    try:
        manifest, dataset = backup_manager.load_backup_dataset(backup_id, project_root=project_root)
    except backup_manager.BackupError as exc:
        raise RestoreError(exc.message, code=exc.code, status_code=exc.status_code) from exc

    source_root_id = manifest.get("project_root_id")
    current_root_id = get_project_root_id(project_root)
    if source_root_id is not None and source_root_id != current_root_id and not allow_foreign_project:
        raise RestoreError(
            _t("api.restore.foreign_project"), code="PROJECT_ROOT_MISMATCH", status_code=409,
            payload={"backup_project_root_id": source_root_id, "current_project_root_id": current_root_id})

    safety = backup_manager.safety_backup(login, display_name, _t("api.restore.safety_comment", backup=backup_id),
                                          project_root=project_root)
    try:
        with open_db(get_database_path(project_root)) as conn:
            result = repository.replace_dataset(conn, dataset, author=login, reason=RESTORE_REASON,
                                                details={"restored_from": backup_id}, before_replace=safety)
    except backup_manager.BackupError as exc:
        raise RestoreError(_t("api.backup.safety_failed", reason=exc.message),
                           code="SAFETY_BACKUP_FAILED", status_code=500) from exc
    if not result.ok:  # the same rules already passed in load_backup_dataset
        raise RestoreError(_t("api.backup.data_invalid", error=result.message), code="INVALID_BACKUP_DATA")
    after = result.value["after"]
    safety_id = after["safety_backup_id"]
    logger.info("Restored from backup %s by %s: epoch %s, safety backup %s", backup_id, login,
                result.value["epoch"], safety_id)
    return {
        "ok": True,
        "restored_from": backup_id,
        "safety_backup": {"id": safety_id, "download_url": f"/api/backups/{safety_id}/download"},
        "epoch": result.value["epoch"],
        "data_version": result.data_version,
        "counts": {key: after[key] for key in ("lessons", "lesson_types", "columns", "catalog_items")},
    }
