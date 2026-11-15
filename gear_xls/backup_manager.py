"""Backups of the schedule database: archive format v2, checks, retention, daily copy.

An archive is a ZIP of manifest.json and schedgen.sqlite3. The database file is a
snapshot taken by the sqlite3 backup API in one step through its own read connection:
in WAL mode a reader sees the last committed state, so it neither waits for nor
includes a write in progress. A writer that holds the database lock while the snapshot
is taken (repository.replace_dataset with safety_backup) gets exactly the state it is
about to replace.

Archives of the former format v1 (JSON, schedule.html and spiski) are listed as invalid
and never restored from the interface; they are migrated offline (api.backup.legacy_format).

Messages are in the language of the request's session (gear_xls/i18n/api.json), Russian
outside a request (GUI, scripts). The daily copy is made by no one: the list shows its
author and comment in the language of the reader, its manifest keeps the Russian ones.

Kinds: manual, safety (right before a mass replacement), uploaded, auto (daily copy;
only the last AUTO_BACKUPS_KEPT are kept, the other kinds are never deleted).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import stat
import struct
import tempfile
import threading
import time
import uuid
import zipfile
import zlib
from datetime import date, datetime, timezone
from typing import Any

from gear_xls import i18n
from gear_xls.runtime_paths import get_backup_dir, get_database_path, get_project_root_id
from gear_xls.storage import repository
from gear_xls.storage.db import (
    BUSY_TIMEOUT_MS, StorageError, get_meta, integrity_check, open_db, set_meta, write_transaction)
from gear_xls.storage.schema import SCHEMA_VERSION

logger = logging.getLogger(__name__)

BACKUP_SCHEMA = "schedgen.web_editor_backup"
BACKUP_SCHEMA_VERSION = 2
LEGACY_SCHEMA_VERSION = 1
MANIFEST_PATH = "manifest.json"
DATABASE_PATH = "schedgen.sqlite3"
ARCHIVE_PATHS = (MANIFEST_PATH, DATABASE_PATH)
BACKUP_ID_RE = re.compile(r"^schedgen_backup_\d{8}_\d{6}_[0-9a-f]{8}$")
BACKUP_FILENAME_RE = re.compile(r"^(schedgen_backup_\d{8}_\d{6}_[0-9a-f]{8})\.zip$")
BACKUP_KINDS = ("manual", "safety", "uploaded", "auto")
CREATED_KINDS = ("manual", "safety", "auto")
AUTO_BACKUPS_KEPT = 30
AUTO_AUTHOR = "system"
DAILY_RETRY_SECONDS = 600

MAX_COMMENT_CHARS = 500
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_ZIP_FILES = 30
MAX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_SINGLE_FILE_UNCOMPRESSED_BYTES = 25 * 1024 * 1024
MAX_JSON_BYTES = 10 * 1024 * 1024


def _t(key: str, **params: Any) -> str:
    return i18n.t(key, i18n.session_lang(), **params)


class BackupError(RuntimeError):
    def __init__(self, message: str, code: str = "BACKUP_ERROR", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


class BackupValidationError(BackupError):
    pass


def _invalid(message: str, code: str = "INVALID_BACKUP") -> BackupValidationError:
    return BackupValidationError(message, code=code, status_code=400)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_timestamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _json_bytes(payload: Any) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_comment(comment: object) -> str:
    normalized = str(comment or "").strip()
    if len(normalized) > MAX_COMMENT_CHARS:
        raise BackupError(_t("api.backup.comment_too_long", max=MAX_COMMENT_CHARS), code="COMMENT_TOO_LONG")
    return normalized


def validate_backup_id(backup_id: object) -> str:
    if not isinstance(backup_id, str) or not BACKUP_ID_RE.fullmatch(backup_id):
        raise _invalid(_t("api.backup.invalid_id"), "INVALID_BACKUP_ID")
    return backup_id


def get_backup_path(backup_id: str, project_root: str | None = None) -> str:
    backup_id = validate_backup_id(backup_id)
    backup_dir = os.path.abspath(get_backup_dir(project_root))
    path = os.path.abspath(os.path.join(backup_dir, f"{backup_id}.zip"))
    if os.path.commonpath([backup_dir, path]) != backup_dir:
        raise _invalid(_t("api.backup.invalid_id"), "INVALID_BACKUP_ID")
    return path


def _existing_backup_path(backup_id: str, project_root: str | None) -> str:
    path = get_backup_path(backup_id, project_root)
    if not os.path.isfile(path):
        raise BackupError(_t("api.backup.not_found"), code="BACKUP_NOT_FOUND", status_code=404)
    return path


def _allocate_backup_destination(backup_dir: str, moment: datetime) -> tuple[str, str]:
    timestamp = moment.astimezone(timezone.utc).strftime("%Y%m%d_%H%M%S")
    for _ in range(100):
        candidate_id = f"schedgen_backup_{timestamp}_{uuid.uuid4().hex[:8]}"
        candidate_path = os.path.join(backup_dir, f"{candidate_id}.zip")
        if not os.path.exists(candidate_path):
            return candidate_id, candidate_path
    raise BackupError(_t("api.backup.filename_collision"), code="BACKUP_FILENAME_COLLISION",
                      status_code=500)


# --- ZIP reading (paths, sizes, no traversal or links) -------------------------------

def _path_limit(path: str) -> int:
    return MAX_JSON_BYTES if path == MANIFEST_PATH else MAX_SINGLE_FILE_UNCOMPRESSED_BYTES


def _validate_zip_entry_info(info: zipfile.ZipInfo) -> None:
    name = info.filename
    unsafe = (not name or "\\" in name or name.startswith("/") or re.match(r"^[A-Za-z]:", name)
              or any(part in ("", ".", "..") for part in name.split("/")))
    if unsafe:
        raise _invalid(_t("api.backup.unsafe_path"), "UNSAFE_ZIP_ENTRY")
    if info.flag_bits & 0x1:
        raise _invalid(_t("api.backup.encrypted"), "ENCRYPTED_ZIP_ENTRY")
    mode = (info.external_attr >> 16) & 0xFFFF
    if (stat.S_IFMT(mode) and not stat.S_ISREG(mode)) or info.is_dir():
        raise _invalid(_t("api.backup.not_regular_file"), "UNSAFE_ZIP_ENTRY")
    if info.file_size > _path_limit(name):
        raise _invalid(_t("api.backup.entry_too_large"), "ZIP_ENTRY_TOO_LARGE")


def _raw_zip_central_directory_names(path: str) -> list[bytes]:
    """Entry names exactly as stored: zipfile turns "\\" into "/" and would hide them."""
    try:
        file_size = os.path.getsize(path)
        with open(path, "rb") as handle:
            tail_size = min(file_size, 65557)
            handle.seek(file_size - tail_size)
            tail = handle.read(tail_size)
            eocd_offset = tail.rfind(b"PK\x05\x06")
            if eocd_offset < 0 or len(tail) - eocd_offset < 22:
                return []
            fields = struct.unpack("<4s4H2LH", tail[eocd_offset:eocd_offset + 22])
            central_dir_size, central_dir_offset = fields[5], fields[6]
            if central_dir_offset + central_dir_size > file_size:
                return []
            handle.seek(central_dir_offset)
            central_dir = handle.read(central_dir_size)
    except OSError:
        return []
    names: list[bytes] = []
    offset = 0
    while offset + 46 <= len(central_dir) and central_dir[offset:offset + 4] == b"PK\x01\x02":
        filename_len = int.from_bytes(central_dir[offset + 28:offset + 30], "little")
        extra_len = int.from_bytes(central_dir[offset + 30:offset + 32], "little")
        comment_len = int.from_bytes(central_dir[offset + 32:offset + 34], "little")
        filename_end = offset + 46 + filename_len
        if filename_end > len(central_dir):
            break
        names.append(central_dir[offset + 46:filename_end])
        offset = filename_end + extra_len + comment_len
    return names


def _load_zip_entries(path: str, names: tuple[str, ...] | None = None) -> dict[str, bytes]:
    """{path: bytes} of every entry (or only of names) after the safety checks of all entries."""
    if any(b"\\" in raw for raw in _raw_zip_central_directory_names(path)):
        raise _invalid(_t("api.backup.unsafe_path"), "UNSAFE_ZIP_ENTRY")
    if not zipfile.is_zipfile(path):
        raise _invalid(_t("api.backup.not_zip"), "INVALID_BACKUP_ZIP")
    try:
        with zipfile.ZipFile(path, "r") as archive:
            infos = archive.infolist()
            if not infos:
                raise _invalid(_t("api.backup.zip_empty"), "EMPTY_BACKUP_ZIP")
            if len(infos) > MAX_ZIP_FILES:
                raise _invalid(_t("api.backup.too_many_files"), "TOO_MANY_ZIP_ENTRIES")
            seen: set[str] = set()
            total_size = 0
            entries: dict[str, bytes] = {}
            for info in infos:
                _validate_zip_entry_info(info)
                if info.filename in seen:
                    raise _invalid(_t("api.backup.duplicate_entry"), "DUPLICATE_ZIP_ENTRY")
                seen.add(info.filename)
                total_size += info.file_size
                if total_size > MAX_UNCOMPRESSED_BYTES:
                    raise _invalid(_t("api.backup.zip_too_large"), "ZIP_TOO_LARGE")
                if names is not None and info.filename not in names:
                    continue
                limit = _path_limit(info.filename)
                with archive.open(info, "r") as handle:
                    data = handle.read(limit + 1)
                if len(data) > limit:
                    raise _invalid(_t("api.backup.entry_too_large"), "ZIP_ENTRY_TOO_LARGE")
                entries[info.filename] = data
            return entries
    except BackupError:
        raise
    except (zipfile.BadZipFile, zlib.error, OSError, RuntimeError, EOFError) as exc:
        raise _invalid(_t("api.backup.zip_corrupt"), "INVALID_BACKUP_ZIP") from exc


def _parse_manifest(data: bytes) -> dict[str, Any]:
    try:
        manifest = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise _invalid(_t("api.backup.manifest_unreadable"), "INVALID_MANIFEST") from exc
    if not isinstance(manifest, dict):
        raise _invalid(_t("api.backup.manifest_not_object"), "INVALID_MANIFEST")
    return manifest


def _check_format(manifest: dict[str, Any]) -> None:
    if manifest.get("schema") != BACKUP_SCHEMA:
        raise _invalid(_t("api.backup.not_schedgen"), "UNSUPPORTED_BACKUP_SCHEMA")
    if manifest.get("schema_version") == LEGACY_SCHEMA_VERSION:
        raise _invalid(_t("api.backup.legacy_format"), "LEGACY_BACKUP_FORMAT")
    if manifest.get("schema_version") != BACKUP_SCHEMA_VERSION:
        raise _invalid(_t("api.backup.unknown_format"), "UNSUPPORTED_BACKUP_SCHEMA_VERSION")


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _check_archive(path: str) -> tuple[dict[str, Any], dict[str, bytes]]:
    """(manifest, entries) after the checks of the archive and its checksums, without opening the database."""
    entries = _load_zip_entries(path)
    if MANIFEST_PATH not in entries:
        raise _invalid(_t("api.backup.manifest_missing"), "BACKUP_FILE_MISSING")
    manifest = _parse_manifest(entries[MANIFEST_PATH])
    _check_format(manifest)
    if set(entries) != set(ARCHIVE_PATHS):
        raise _invalid(_t("api.backup.unexpected_files"), "UNEXPECTED_BACKUP_FILE")
    if manifest.get("backup_kind") not in BACKUP_KINDS:
        raise _invalid(_t("api.backup.unknown_kind"), "INVALID_MANIFEST")
    if not all(_is_count(manifest.get(key)) for key in ("epoch", "data_version", "db_schema_version")):
        raise _invalid(_t("api.backup.manifest_incomplete"), "INVALID_MANIFEST")
    files = manifest.get("files")
    data = entries[DATABASE_PATH]
    expected = [{"path": DATABASE_PATH, "sha256": _sha256(data), "size": len(data)}]
    if not isinstance(files, list) or files != expected:
        raise _invalid(_t("api.backup.checksum"), "CHECKSUM_MISMATCH")
    return manifest, entries


def _peek_manifest(path: str) -> dict[str, Any] | None:
    """manifest.json of any archive for display and retention, or None."""
    try:
        return _parse_manifest(_load_zip_entries(path, (MANIFEST_PATH,))[MANIFEST_PATH])
    except (BackupError, KeyError):
        return None


# --- The database file ---------------------------------------------------------

def _snapshot(db_path: str, target: str) -> None:
    """Copy the database into target with the backup API in one step (one consistent read)."""
    if not os.path.isfile(db_path):
        raise StorageError(_t("api.backup.database_missing", path=db_path))
    source = sqlite3.connect(db_path, timeout=BUSY_TIMEOUT_MS / 1000)
    try:
        destination = sqlite3.connect(target)
        try:
            source.backup(destination)  # pages=-1: the whole database in a single step
            destination.execute("PRAGMA journal_mode = DELETE")  # self-contained file, no -wal
        finally:
            destination.close()
    finally:
        source.close()


def _inspect_database(path: str, *, strict: bool) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """(info, dataset) of a snapshot file: integrity and schema; strict adds the record rules.

    info = {db_schema_version, epoch, data_version, counts}; dataset is for
    repository.replace_dataset and only returned when strict.
    """
    try:
        conn = sqlite3.connect(path, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            if integrity_check(conn) != ["ok"]:
                raise _invalid(_t("api.backup.database_corrupt"), "DATABASE_CORRUPT")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if not 1 <= version <= SCHEMA_VERSION:
                raise _invalid(_t("api.backup.schema_unsupported", version=version, latest=SCHEMA_VERSION),
                               "UNSUPPORTED_DATABASE_SCHEMA")
            state = repository.read_state(conn)
            counts = repository.dataset_counts(conn)
        finally:
            conn.close()
    except BackupError:
        raise
    except (sqlite3.Error, TypeError, ValueError, KeyError) as exc:
        raise _invalid(_t("api.backup.database_unreadable", error=exc), "DATABASE_UNREADABLE") from exc
    info = {"db_schema_version": version, "epoch": state["epoch"], "data_version": state["data_version"],
            "counts": counts}
    if not strict:
        return info, None
    dataset, error = repository.prepare_dataset(
        {"lessons": state["lessons"], "columns": state["columns"], "catalog": state["catalog"]})
    if error:
        raise _invalid(_t("api.backup.data_invalid", error=error), "INVALID_BACKUP_DATA")
    return info, dataset


def _check_database(manifest: dict[str, Any], data: bytes, work_dir: str) -> dict[str, Any]:
    """Strict check of the archived database against its manifest; the dataset to restore."""
    db_file = os.path.join(work_dir, DATABASE_PATH)
    with open(db_file, "wb") as handle:
        handle.write(data)
    info, dataset = _inspect_database(db_file, strict=True)
    if any(manifest.get(key) != value for key, value in info.items()):
        raise _invalid(_t("api.backup.manifest_mismatch"), "MANIFEST_MISMATCH")
    return dataset


def _write_zip(path: str, manifest: dict[str, Any], database: bytes) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST_PATH, _json_bytes(manifest))
        archive.writestr(DATABASE_PATH, database)


def _work_dir(backup_dir: str):
    # Inside the backup folder, so the finished archive is moved there without copying.
    os.makedirs(backup_dir, exist_ok=True)
    return tempfile.TemporaryDirectory(prefix=".work_", dir=backup_dir)


# --- Creating, uploading, reading ------------------------------------------------

def create_backup(created_by: str, created_by_display_name: str, comment: object = "",
                  backup_kind: str = "manual", *, project_root: str | None = None) -> dict[str, Any]:
    """Archive a snapshot of the database; the metadata of the new backup."""
    comment = normalize_comment(comment)
    if backup_kind not in CREATED_KINDS:
        raise BackupError(_t("api.backup.unknown_kind"), code="INVALID_BACKUP_KIND")
    backup_dir = get_backup_dir(project_root)
    moment = _utc_now()
    with _work_dir(backup_dir) as work:
        db_file = os.path.join(work, DATABASE_PATH)
        _snapshot(get_database_path(project_root), db_file)
        info, _ = _inspect_database(db_file, strict=False)
        with open(db_file, "rb") as handle:
            database = handle.read()
        manifest = {
            "schema": BACKUP_SCHEMA,
            "schema_version": BACKUP_SCHEMA_VERSION,
            "backup_kind": backup_kind,
            "created_at": _format_timestamp(moment),
            "created_by": str(created_by or ""),
            "created_by_display_name": str(created_by_display_name or ""),
            "comment": comment,
            "project_root_id": get_project_root_id(project_root),
            "app": "Kolibri SchedGen",
            **info,
            "files": [{"path": DATABASE_PATH, "sha256": _sha256(database), "size": len(database)}],
        }
        archive = os.path.join(work, "archive.zip")
        _write_zip(archive, manifest, database)
        _check_archive(archive)
        backup_id, final_path = _allocate_backup_destination(backup_dir, moment)
        os.replace(archive, final_path)
    return _metadata(backup_id, final_path, manifest, project_root=project_root)


def safety_backup(created_by: str, created_by_display_name: str, comment: str, *,
                  project_root: str | None = None):
    """before_replace of repository.replace_dataset: a safety backup of the state being replaced."""
    def make(_conn):
        backup = create_backup(created_by, created_by_display_name, comment, "safety", project_root=project_root)
        return {"safety_backup_id": backup["id"]}
    return make


def _copy_upload(file_stream, target: str) -> None:
    if file_stream is None:
        raise _invalid(_t("api.backup.upload_missing"), "MISSING_UPLOAD_FILE")
    total = 0
    with open(target, "wb") as handle:
        while True:
            chunk = file_stream.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_UPLOAD_BYTES:
                raise BackupValidationError(_t("api.backup.upload_too_large"), code="UPLOAD_TOO_LARGE", status_code=413)
            handle.write(chunk)
    if total == 0:
        raise _invalid(_t("api.backup.upload_empty"), "EMPTY_UPLOAD_FILE")


def _original_filename(value: object) -> str:
    name = str(value or "").replace("\x00", "").strip().replace("\\", "/").split("/")[-1]
    name = "".join(ch if ch >= " " and ch != "\x7f" else " " for ch in name)
    return " ".join(name.split())[:255]


def store_uploaded_backup(file_stream, original_filename: object, uploaded_by: str,
                          uploaded_by_display_name: str, *, project_root: str | None = None) -> dict[str, Any]:
    """Check an uploaded archive strictly and keep it as a backup of kind uploaded."""
    backup_dir = get_backup_dir(project_root)
    moment = _utc_now()
    with _work_dir(backup_dir) as work:
        source = os.path.join(work, "upload.zip")
        _copy_upload(file_stream, source)
        manifest, entries = _check_archive(source)
        _check_database(manifest, entries[DATABASE_PATH], work)
        manifest = dict(manifest, backup_kind="uploaded", uploaded_at=_format_timestamp(moment),
                        uploaded_by=str(uploaded_by or ""),
                        uploaded_by_display_name=str(uploaded_by_display_name or ""))
        manifest.pop("uploaded_original_filename", None)
        if _original_filename(original_filename):
            manifest["uploaded_original_filename"] = _original_filename(original_filename)
        archive = os.path.join(work, "archive.zip")
        _write_zip(archive, manifest, entries[DATABASE_PATH])
        _check_archive(archive)
        backup_id, final_path = _allocate_backup_destination(backup_dir, moment)
        os.replace(archive, final_path)
    return _metadata(backup_id, final_path, manifest, project_root=project_root)


def load_backup_dataset(backup_id: str, *, project_root: str | None = None) -> tuple[dict[str, Any], dict]:
    """(manifest, dataset) of a stored backup after the strict check; nothing is written."""
    path = _existing_backup_path(backup_id, project_root)
    manifest, entries = _check_archive(path)
    with _work_dir(get_backup_dir(project_root)) as work:
        dataset = _check_database(manifest, entries[DATABASE_PATH], work)
    return manifest, dataset


def _metadata(backup_id: str, path: str, manifest: dict[str, Any] | None, *, project_root: str | None,
              invalid_reason: str | None = None) -> dict[str, Any]:
    manifest = manifest or {}
    if manifest.get("backup_kind") == "auto" and manifest.get("created_by") == AUTO_AUTHOR:
        manifest = dict(manifest, created_by_display_name=_t("api.backup.auto_author"),
                        comment=_t("api.backup.auto_comment"))
    source_root_id = manifest.get("project_root_id")
    return {
        "id": backup_id,
        "filename": os.path.basename(path),
        "format_version": manifest.get("schema_version"),
        "backup_kind": manifest.get("backup_kind"),
        "created_at": manifest.get("created_at"),
        "created_by": manifest.get("created_by"),
        "created_by_display_name": manifest.get("created_by_display_name"),
        "uploaded_at": manifest.get("uploaded_at"),
        "uploaded_by": manifest.get("uploaded_by"),
        "uploaded_by_display_name": manifest.get("uploaded_by_display_name"),
        "uploaded_original_filename": manifest.get("uploaded_original_filename"),
        "comment": manifest.get("comment") or "",
        "epoch": manifest.get("epoch"),
        "data_version": manifest.get("data_version"),
        "counts": manifest.get("counts"),
        "project_root_id": source_root_id,
        "project_root_matches": (None if source_root_id is None
                                 else source_root_id == get_project_root_id(project_root)),
        "size": os.path.getsize(path) if os.path.exists(path) else None,
        "valid": invalid_reason is None,
        "invalid_reason": invalid_reason,
        "download_url": f"/api/backups/{backup_id}/download" if BACKUP_ID_RE.fullmatch(backup_id) else None,
    }


def list_backups(project_root: str | None = None) -> list[dict[str, Any]]:
    """Every archive, newest first. Built from manifests and checksums; the database inside is
    checked strictly on upload and restore, which keeps the list fast with the daily copies."""
    backup_dir = get_backup_dir(project_root)
    os.makedirs(backup_dir, exist_ok=True)
    backups = []
    for filename in os.listdir(backup_dir):
        path = os.path.join(backup_dir, filename)
        if not filename.endswith(".zip") or not os.path.isfile(path):
            continue
        backup_id = filename[:-4]
        manifest, reason = None, None
        try:
            manifest, _ = _check_archive(path)
        except BackupError as exc:
            reason = exc.message
        if not BACKUP_ID_RE.fullmatch(backup_id):
            reason = reason or _t("api.backup.bad_filename")
        backups.append(_metadata(backup_id, path, manifest or _peek_manifest(path), project_root=project_root,
                                 invalid_reason=reason))
    backups.sort(key=lambda item: item["filename"], reverse=True)
    return backups


# --- Automatic copies --------------------------------------------------------------

def prune_auto_backups(keep: int = AUTO_BACKUPS_KEPT, *, project_root: str | None = None) -> list[str]:
    """Delete automatic backups beyond the newest keep; the ids removed."""
    backup_dir = get_backup_dir(project_root)
    autos = []
    for filename in os.listdir(backup_dir):
        match = BACKUP_FILENAME_RE.fullmatch(filename)
        if not match:
            continue
        manifest = _peek_manifest(os.path.join(backup_dir, filename))
        if manifest and manifest.get("schema_version") == BACKUP_SCHEMA_VERSION \
                and manifest.get("backup_kind") == "auto":
            autos.append((str(manifest.get("created_at") or ""), filename, match.group(1)))
    autos.sort()
    removed = []
    for _, filename, backup_id in autos[:max(len(autos) - keep, 0)]:
        os.remove(os.path.join(backup_dir, filename))
        removed.append(backup_id)
    return removed


_daily_lock = threading.Lock()
_daily_done: dict[str, str] = {}  # database path -> local date of its automatic backup
_daily_retry_at: dict[str, float] = {}  # database path -> monotonic time of the next try after a failure


def ensure_daily_backup(today: date | None = None, *, project_root: str | None = None) -> dict[str, Any] | None:
    """The automatic backup of the day, made by the first change or feed poll of that day.

    The check and the mark (meta last_auto_backup) are one write transaction, so
    concurrent requests and processes make a single copy; the in-process mark spares
    the database on the later polls. A failure is retried after DAILY_RETRY_SECONDS.
    Returns the metadata of a new backup or None.
    """
    day = (today or date.today()).isoformat()
    db_path = get_database_path(project_root)
    if _daily_done.get(db_path) == day or time.monotonic() < _daily_retry_at.get(db_path, 0):
        return None
    if not _daily_lock.acquire(blocking=False):
        return None  # another request of this process is making it
    try:
        backup = None
        with open_db(db_path) as conn:
            with write_transaction(conn):
                if (get_meta(conn, "last_auto_backup") or {}).get("date") != day:
                    backup = create_backup(AUTO_AUTHOR, i18n.text("api.backup.auto_author", i18n.DEFAULT_LANG),
                                           i18n.text("api.backup.auto_comment", i18n.DEFAULT_LANG), "auto",
                                           project_root=project_root)
                    set_meta(conn, "last_auto_backup",
                             {"date": day, "backup_id": backup["id"], "created_at": backup["created_at"]})
        _daily_done[db_path] = day
    except Exception:
        _daily_retry_at[db_path] = time.monotonic() + DAILY_RETRY_SECONDS
        raise
    finally:
        _daily_lock.release()
    if backup:
        removed = prune_auto_backups(project_root=project_root)
        logger.info("Daily automatic backup %s created; old automatic backups removed: %s",
                    backup["id"], ", ".join(removed) or "none")
    return backup
