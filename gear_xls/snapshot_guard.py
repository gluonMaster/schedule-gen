"""Snapshot provenance checks and guarded application of a generated editor (Excel path).

The generation from Excel (gear_xls/integration.py) writes the former JSON/HTML files
under their file locks (individual, then base) and compares revisions inside them.
Phase 07 of the SQLite series replaces this path and removes the module.
"""
import json
import os
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from gear_xls.base_schedule_manager import _acquire_file_lock, _normalize_revision, _release_file_lock
from gear_xls.schedule_exchange import normalize_sync_metadata

BASE_FILE = "base_schedule.json"
INDIVIDUAL_FILE = "individual_lessons.json"
LOCK_WAIT_SECONDS = 10.0
LEGACY_IMPORT_MESSAGE = (
    "Excel без метаданных исходного снимка допустим только для первичного импорта "
    "в пустое состояние. Сначала создайте актуальный экспорт."
)


class SnapshotConflictError(RuntimeError):
    """The snapshot may not replace or publish the current editor state."""


def _state_is_empty(base_state, individual_state):
    return not (base_state.get("blocks") or base_state.get("published_at")
                or individual_state.get("blocks") or individual_state.get("last_modified"))


def snapshot_conflict(sync_metadata, base_state, individual_state):
    """Why a normalized snapshot may not replace/publish the current state, or None."""
    if sync_metadata is None:
        return None if _state_is_empty(base_state, individual_state) else LEGACY_IMPORT_MESSAGE
    if sync_metadata["snapshot_scope"] != "full":
        return "Частичный Excel-снимок не может заменять состояние редактора."
    changed = []
    if _normalize_revision(sync_metadata["source_base_revision"]) != _normalize_revision(base_state.get("published_at")):
        changed.append("базовое расписание")
    if _normalize_revision(sync_metadata["source_individual_revision"]) != _normalize_revision(
            individual_state.get("last_modified")):
        changed.append("индивидуальные занятия/аренда")
    if changed:
        return ("После экспорта изменилось: " + ", ".join(changed) + ". Результат не применён: "
                "создайте новый экспорт из веб-редактора и повторите.")
    return None


def read_editor_state(state_dir):
    """Raw base/individual state without pruning; unreadable files are not treated as empty."""
    states = []
    for name, empty in ((BASE_FILE, {"published_at": None, "blocks": []}),
                        (INDIVIDUAL_FILE, {"last_modified": None, "blocks": []})):
        path = os.path.join(state_dir, name)
        if not os.path.exists(path):
            states.append(dict(empty))
            continue
        try:
            with open(path, "r", encoding="utf-8") as source:
                data = json.load(source)
        except (OSError, ValueError) as exc:
            raise SnapshotConflictError(f"Не удалось прочитать {name}: {exc}") from exc
        if not isinstance(data, dict):
            raise SnapshotConflictError(f"Некорректное содержимое {name}")
        states.append(data)
    return states[0], states[1]


def check_snapshot_current(sync_metadata, state_dir):
    message = snapshot_conflict(normalize_sync_metadata(sync_metadata), *read_editor_state(state_dir))
    if message:
        raise SnapshotConflictError(message)


@contextmanager
def _waiting_file_lock(path, timeout):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    deadline = time.monotonic() + timeout
    with open(path, "a+b") as lock_fp:
        while True:
            try:
                backend = _acquire_file_lock(lock_fp)
                break
            except RuntimeError:
                if time.monotonic() >= deadline:
                    raise SnapshotConflictError(
                        "Состояние редактора занято другой операцией. Повторите генерацию позже."
                    ) from None
                time.sleep(0.05)
        try:
            yield
        finally:
            _release_file_lock(lock_fp, backend)


@contextmanager
def locked_editor_state(state_dir, timeout=LOCK_WAIT_SECONDS):
    with _waiting_file_lock(os.path.join(state_dir, INDIVIDUAL_FILE + ".lock"), timeout):
        with _waiting_file_lock(os.path.join(state_dir, BASE_FILE + ".lock"), timeout):
            yield


def _prepared_blocks(individual_blocks, sync_metadata):
    blocks = [dict(block) for block in individual_blocks or []]
    seen_ids = set()
    for block in blocks:
        if not block.get("id"):
            if sync_metadata is not None:
                raise SnapshotConflictError("Управляемая запись снимка не содержит block_id")
            block["id"] = str(uuid.uuid4())  # one-time primary legacy import only
        if block["id"] in seen_ids:
            raise SnapshotConflictError(f"Duplicate block_id: {block['id']}")
        seen_ids.add(block["id"])
    return blocks


def _json_bytes(payload):
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def _replace_file(path, data):
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory, delete=False, suffix=".tmp") as tmp:
        tmp.write(data)
    try:
        os.replace(tmp.name, path)
    finally:
        if os.path.exists(tmp.name):
            os.unlink(tmp.name)


def replace_files_with_rollback(operations):
    """Atomic per-file writes; already replaced files get their previous bytes back on failure."""
    previous = {}
    for path, _data in operations:
        previous[path] = None
        if os.path.exists(path):
            with open(path, "rb") as source:
                previous[path] = source.read()
    replaced = []
    try:
        for path, data in operations:
            _replace_file(path, data)
            replaced.append(path)
    except Exception as exc:
        failures = []
        for path in reversed(replaced):
            try:
                if previous[path] is None:
                    os.remove(path)
                else:
                    _replace_file(path, previous[path])
            except Exception as rollback_exc:  # report every file that could not be restored
                failures.append(f"{path}: {rollback_exc}")
        if failures:
            raise SnapshotConflictError(
                "Применение генерации прервано, откат не завершён: " + "; ".join(failures)
            ) from exc
        raise SnapshotConflictError(
            f"Применение генерации прервано ({exc}); прежние HTML/JSON восстановлены."
        ) from exc


def apply_generated_state(individual_blocks, sync_metadata, state_dir, html_source=None, html_target=None):
    """Replace the editor HTML/JSON with a prepared generation if its snapshot is still current."""
    sync_metadata = normalize_sync_metadata(sync_metadata)
    if sync_metadata is not None and sync_metadata["snapshot_scope"] != "full":
        raise SnapshotConflictError("Частичный Excel-снимок не может заменять состояние редактора.")
    blocks = _prepared_blocks(individual_blocks, sync_metadata)
    html_bytes = None
    if html_source is not None:
        with open(html_source, "rb") as source:
            html_bytes = source.read()

    with locked_editor_state(state_dir):
        base_state, individual_state = read_editor_state(state_dir)
        message = snapshot_conflict(sync_metadata, base_state, individual_state)
        if message:
            raise SnapshotConflictError(message)
        if sync_metadata is not None:
            current_ids = {block.get("id") for block in individual_state.get("blocks", []) if isinstance(block, dict)}
            generated_ids = {block["id"] for block in blocks}
            if current_ids != generated_ids:
                raise SnapshotConflictError(
                    "Управляемые записи результата не совпадают с экспортированным снимком "
                    f"(нет: {sorted(current_ids - generated_ids)}, лишние: {sorted(generated_ids - current_ids)})."
                )
        # A generation always gets a new individual revision so the same snapshot applies only once.
        revision = datetime.now(timezone.utc).isoformat()
        operations = []
        if html_bytes is not None:
            operations.append((html_target, html_bytes))
        operations.append((os.path.join(state_dir, BASE_FILE),
                           _json_bytes({"published_at": None, "published_by": None, "blocks": []})))
        operations.append((os.path.join(state_dir, INDIVIDUAL_FILE),
                           _json_bytes({"last_modified": revision, "blocks": blocks})))
        replace_files_with_rollback(operations)
    return revision
