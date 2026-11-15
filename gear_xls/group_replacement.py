"""Replacement of all group lessons in one transaction: the optimizer result (button 3,
gear_xls.excel_db_import) and «Новое расписание» of the admin's menu.

repository.replace_dataset with lesson_types={"group"}: managed lessons stay as they are.
Inside the transaction, under its write lock, the caller's check runs first (it raises
ReplacementRefused and nothing changes), then a safety backup of exactly the state being
replaced. The epoch grows, so every open editor page reloads the data. The comment of the
safety backup of «Новое расписание» is in the language of the admin's session.
"""
import logging

from gear_xls import backup_manager, i18n
from gear_xls.day_constants import WEB_EDITOR_DAYS
from gear_xls.runtime_paths import get_database_path
from gear_xls.storage import repository
from gear_xls.storage.db import open_db

logger = logging.getLogger(__name__)

NEW_SCHEDULE_REASON = "new_schedule"
OPTIMIZER_RESULT_REASON = "optimizer_result"
# Room columns of a new schedule on every day: BUILDING_ROOMS of the former menu.js.
DEFAULT_ROOMS = {
    "Villa": ("K.06", "K.07", "K.08", "K.11", "0.05", "0.06", "0.08",
              "1.03", "1.05", "1.06", "1.09", "2.03", "2.04", "2.05", "2.07", "2.09"),
    "Kolibri": ("0.3", "2.2", "2.3", "2.4", "2.5", "2.6", "2.7"),
}


class ReplacementRefused(RuntimeError):
    """The check inside the transaction refused the replacement; the database is unchanged."""

    def __init__(self, message, details=()):
        super().__init__(message)
        self.message = message
        self.details = list(details)


def default_columns():
    return [{"building": building, "day": day, "room": room}
            for building, rooms in DEFAULT_ROOMS.items() for day in WEB_EDITOR_DAYS for room in rooms]


def group_count(conn):
    return repository.dataset_counts(conn)["lesson_types"].get("group", 0)


def replace_group_lessons(lessons, *, author, display_name, reason, comment, columns=None, check=None,
                          details=None, project_root=None):
    """repository.WriteResult of the replacement; value["after"] holds safety_backup_id.

    Raises ReplacementRefused (check), backup_manager.BackupError (the safety backup) or
    a database error; each leaves the database as it was.
    """
    safety = backup_manager.safety_backup(author, display_name, comment, project_root=project_root)

    def before_replace(conn):
        if check is not None:
            check(conn)
        return safety(conn)

    dataset = {"lessons": lessons}
    if columns is not None:
        dataset["columns"] = columns
    with open_db(get_database_path(project_root)) as conn:
        return repository.replace_dataset(conn, dataset, author=author, reason=reason, lesson_types={"group"},
                                          details=details, before_replace=before_replace)


def summary(result):
    """Answer fields of a done replacement: epoch, data_version, safety backup, counts."""
    after = result.value["after"]
    safety_id = after["safety_backup_id"]
    return {
        "epoch": result.value["epoch"],
        "data_version": result.data_version,
        "safety_backup": {"id": safety_id, "download_url": f"/api/backups/{safety_id}/download"},
        "removed_group_lessons": result.value["before"]["lesson_types"].get("group", 0),
        "counts": {key: after[key] for key in ("lessons", "lesson_types", "columns")},
    }


def new_schedule(author, display_name, *, project_root=None):
    """Delete every group lesson and set the default room columns; managed lessons stay."""
    result = replace_group_lessons([], author=author, display_name=display_name, reason=NEW_SCHEDULE_REASON,
                                   comment=i18n.t("api.new_schedule.safety_comment", i18n.session_lang()),
                                   columns=default_columns(),
                                   project_root=project_root)
    if not result.ok:  # the default columns always pass; kept as a guard
        raise RuntimeError(result.message)
    answer = summary(result)
    logger.info("New schedule by %s: %s group lessons removed, epoch %s, safety backup %s", author,
                answer["removed_group_lessons"], answer["epoch"], answer["safety_backup"]["id"])
    return answer
