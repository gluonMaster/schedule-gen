import json
import logging
import os
import sys
import tempfile
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(THIS_DIR)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from gear_xls.runtime_paths import (
    get_individual_lessons_path,
    get_schedule_html_path,
)
from gear_xls.day_constants import TRIAL_ONLY_DAYS, WEB_EDITOR_DAY_SET
from gear_xls.html_block_parser import ACTIVITY_BLOCK_PATTERN, parse_activity_block
from gear_xls.lesson_rules import (
    MANAGED_TYPES,
    ROLE_ALLOWED_TYPES,
    TRIAL_EXPIRED_ERROR,
    is_expired_trial,
    normalize_rental_dates,
    normalize_text_fields,
    normalize_trial_dates,
    optional_text_error,
    required_field_error,
    sunday_error,
    time_range_error,
)
from gear_xls.snapshot_guard import schedule_html_revision, write_guard_error

try:
    from . import lock_manager
except ImportError:
    import lock_manager

try:
    from .base_schedule_manager import (
        BASE_SCHEDULE_PATH,
        _normalize_revision,
        base_has_group_lessons_in_column,
        get_base_revision,
        get_base_schedule,
        publish_base as _publish_base,
        BaseScheduleValidationError,
    )
except ImportError:
    from base_schedule_manager import (
        BASE_SCHEDULE_PATH,
        _normalize_revision,
        base_has_group_lessons_in_column,
        get_base_revision,
        get_base_schedule,
        publish_base as _publish_base,
        BaseScheduleValidationError,
    )


INDIVIDUAL_LESSONS_PATH = get_individual_lessons_path()
INDIVIDUAL_LOCK_PATH = INDIVIDUAL_LESSONS_PATH + ".lock"
SCHEDULE_HTML_PATH = get_schedule_html_path()
VALID_DAYS = WEB_EDITOR_DAY_SET
_ind_mutex = threading.Lock()
logger = logging.getLogger(__name__)


def _empty_state():
    return {"last_modified": None, "blocks": []}


def _acquire_file_lock(fp):
    try:
        import msvcrt

        fp.seek(0)
        if os.path.getsize(fp.name) == 0:
            fp.write(b"0")
            fp.flush()
            fp.seek(0)
        msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
        return "msvcrt"
    except ImportError:
        try:
            import fcntl
        except ImportError as exc:
            raise RuntimeError("Cannot acquire file lock") from exc
        try:
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return "fcntl"
        except OSError as exc:
            raise RuntimeError("Cannot acquire file lock") from exc
    except OSError as exc:
        raise RuntimeError("Cannot acquire file lock") from exc


def _release_file_lock(fp, backend):
    try:
        if backend == "msvcrt":
            import msvcrt

            fp.seek(0)
            msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)
            return
        if backend == "fcntl":
            import fcntl

            fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
    except Exception as exc:
        logger.warning("Failed to release individual lock: %s", exc)


@contextmanager
def _locked_individual_file():
    os.makedirs(os.path.dirname(INDIVIDUAL_LOCK_PATH), exist_ok=True)
    with open(INDIVIDUAL_LOCK_PATH, "a+b") as lock_fp:
        backend = _acquire_file_lock(lock_fp)
        try:
            yield
        finally:
            _release_file_lock(lock_fp, backend)


def _read_individual():
    if not os.path.exists(INDIVIDUAL_LESSONS_PATH):
        return _empty_state()
    try:
        with open(INDIVIDUAL_LESSONS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return _empty_state()
        blocks = data.get("blocks", [])
        return {
            "last_modified": data.get("last_modified"),
            "blocks": blocks if isinstance(blocks, list) else [],
        }
    except Exception as exc:
        logger.warning("Failed to read individual lessons: %s", exc)
        return _empty_state()


def _write_individual(state):
    os.makedirs(os.path.dirname(INDIVIDUAL_LESSONS_PATH), exist_ok=True)
    payload = {
        "last_modified": datetime.utcnow().isoformat(),
        "blocks": state.get("blocks", []),
    }
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=os.path.dirname(INDIVIDUAL_LESSONS_PATH),
            delete=False,
            suffix=".tmp",
            mode="w",
            encoding="utf-8",
        ) as tmp:
            json.dump(payload, tmp, ensure_ascii=False, indent=2)
            tmp_path = tmp.name
        os.replace(tmp_path, INDIVIDUAL_LESSONS_PATH)
        state["last_modified"] = payload["last_modified"]
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _pristine_individual_state(state):
    return state.get("last_modified") is None and not state.get("blocks")


def _parse_embedded_individual_block(attrs_text, body):
    block = parse_activity_block(attrs_text, body)
    if block is None or block["lesson_type"] not in MANAGED_TYPES:
        return None
    block["id"] = block["id"] or str(uuid.uuid4())

    error = _validate_block(block, "admin")
    if error:
        logger.warning("Skip embedded non-group block due to validation error: %s", error)
        return None

    return block


def _load_embedded_individual_blocks():
    if not os.path.exists(SCHEDULE_HTML_PATH):
        return []

    try:
        with open(SCHEDULE_HTML_PATH, "r", encoding="utf-8") as f:
            html = f.read()
    except Exception as exc:
        logger.warning("Failed to read schedule HTML for individual bootstrap: %s", exc)
        return []

    blocks = []
    for match in ACTIVITY_BLOCK_PATTERN.finditer(html):
        block = _parse_embedded_individual_block(
            match.group("attrs"), match.group("body")
        )
        if block:
            blocks.append(block)
    return blocks


def _bootstrap_individual_from_html_if_needed(state):
    embedded_blocks = []

    if not _pristine_individual_state(state):
        return state

    if get_base_schedule().get("published_at") is not None:
        return state

    embedded_blocks = _load_embedded_individual_blocks()
    if not embedded_blocks:
        return state

    state["blocks"] = embedded_blocks
    _write_individual(state)
    logger.info(
        "Bootstrapped %d non-group blocks from %s into individual_lessons.json",
        len(embedded_blocks),
        SCHEDULE_HTML_PATH,
    )
    return state


# The JSON layer manages only non-group records; group goes through publish_base.
_ROLE_ALLOWED_TYPES = {role: types & MANAGED_TYPES for role, types in ROLE_ALLOWED_TYPES.items()}


class EditorWriteRejected(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _guard_error(state, guard, check_revision=True):
    # Ownership and revision are compared under the same file lock as the write.
    if guard is None:
        return None
    return write_guard_error(lock_manager.get_lock_status(), state.get("last_modified"), guard, check_revision)


@dataclass
class IndividualMutationResult:
    value: object = None
    error: str | None = None
    individual_revision: str | None = None
    individual_cleanup_removed: int = 0
    cleanup_removed_ids: list | None = None

    def __iter__(self):
        yield self.value
        yield self.error

    @property
    def force_individual_refresh(self):
        return self.individual_cleanup_removed > 0


def _today_local_date() -> date:
    return datetime.now().date()


def _is_expired_trial_block(block, today=None):
    return is_expired_trial(block, today or _today_local_date())


def _prune_expired_trial_blocks(state, today=None):
    blocks = state.get("blocks", []) if isinstance(state, dict) else []
    if not isinstance(blocks, list) or not blocks:
        return {"removed": 0, "removed_ids": []}

    today = today or _today_local_date()
    remaining = []
    removed_ids = []

    for block in blocks:
        if _is_expired_trial_block(block, today=today):
            removed_ids.append(block.get("id") if isinstance(block, dict) else None)
        else:
            remaining.append(block)

    if removed_ids:
        state["blocks"] = remaining

    return {"removed": len(removed_ids), "removed_ids": removed_ids}


def _validate_trial_not_expired_for_write(block, today=None):
    if _is_expired_trial_block(block, today=today):
        return TRIAL_EXPIRED_ERROR
    return None


def _mutation_result(value, error, state, cleanup):
    return IndividualMutationResult(
        value=value,
        error=error,
        individual_revision=state.get("last_modified") if isinstance(state, dict) else None,
        individual_cleanup_removed=int(cleanup.get("removed") or 0) if isinstance(cleanup, dict) else 0,
        cleanup_removed_ids=list(cleanup.get("removed_ids") or []) if isinstance(cleanup, dict) else [],
    )


def _finish_mutation(value, error, state, cleanup, should_write):
    if should_write:
        _write_individual(state)
    return _mutation_result(value, error, state, cleanup)


def _validate_block(block, role):
    error = required_field_error(block)
    if error:
        return error
    if block["day"] not in VALID_DAYS:
        return "Invalid day"
    allowed = _ROLE_ALLOWED_TYPES.get(role)
    if block.get("lesson_type") not in (allowed or set()):
        return "Forbidden lesson_type"
    error = sunday_error(block["day"], block.get("lesson_type"))
    if error:
        return error
    if block.get("lesson_type") == "rental":
        error = (optional_text_error(block) or time_range_error(block["start_time"], block["end_time"])
                 or normalize_rental_dates(block))
        if error:
            return error
    else:
        block.pop("rental_dates", None)
    if block.get("lesson_type") == "trial":
        error = normalize_trial_dates(block)
        if error:
            return error
    else:
        # Strip trial_dates from non-trial blocks to avoid stale data
        block.pop("trial_dates", None)
    for name, min_value in (("start_row", 0), ("row_span", 1)):
        value = block.get(name)
        if value is None:
            continue
        try:
            value = int(value)
        except (TypeError, ValueError):
            return f"{name} invalid"
        if value < min_value:
            return f"{name} invalid"
        block[name] = value
    return None


def get_individual_lessons():
    with _ind_mutex:
        with _locked_individual_file():
            state = _read_individual()
            state = _bootstrap_individual_from_html_if_needed(state)
            cleanup = _prune_expired_trial_blocks(state)
            if cleanup["removed"]:
                _write_individual(state)
                logger.info(
                    "Removed %d expired trial blocks from individual state",
                    cleanup["removed"],
                )
            return state


def get_individual_revision(prune_expired=True):
    if prune_expired:
        return get_individual_lessons().get("last_modified")
    with _ind_mutex:
        with _locked_individual_file():
            return _read_individual().get("last_modified")


def add_block(block, role, guard=None):
    with _ind_mutex:
        with _locked_individual_file():
            state = _read_individual()
            error = _guard_error(state, guard)
            if error:
                return _mutation_result(None, error, state, None)
            cleanup = _prune_expired_trial_blocks(state)
            new_block = normalize_text_fields(block)
            error = _validate_block(new_block, role)
            if error:
                return _finish_mutation(None, error, state, cleanup, cleanup["removed"] > 0)
            error = _validate_trial_not_expired_for_write(new_block)
            if error:
                return _finish_mutation(None, error, state, cleanup, cleanup["removed"] > 0)
            new_block["id"] = str(uuid.uuid4())
            state["blocks"].append(new_block)
            return _finish_mutation(new_block, None, state, cleanup, True)


def update_block(block_id, updates, role, guard=None):
    with _ind_mutex:
        with _locked_individual_file():
            state = _read_individual()
            error = _guard_error(state, guard)
            if error:
                return _mutation_result(None, error, state, None)
            cleanup = _prune_expired_trial_blocks(state)
            for index, block in enumerate(state["blocks"]):
                if block.get("id") != block_id:
                    continue
                if block.get("lesson_type") not in _ROLE_ALLOWED_TYPES.get(role, set()):
                    return _finish_mutation(None, "Forbidden lesson_type", state, cleanup, cleanup["removed"] > 0)
                merged = dict(block)
                merged.update(normalize_text_fields(updates))
                merged["id"] = block_id
                if block.get("lesson_type") == "rental" and merged.get("lesson_type") != "rental":
                    return _finish_mutation(None, "Rental lesson_type cannot be changed", state, cleanup, cleanup["removed"] > 0)
                error = _validate_block(merged, role)
                if error:
                    return _finish_mutation(None, error, state, cleanup, cleanup["removed"] > 0)
                error = _validate_trial_not_expired_for_write(merged)
                if error:
                    return _finish_mutation(None, error, state, cleanup, cleanup["removed"] > 0)
                state["blocks"][index] = merged
                return _finish_mutation(merged, None, state, cleanup, True)
            error = "EXPIRED_TRIAL_PRUNED" if block_id in cleanup.get("removed_ids", []) else "NOT_FOUND"
            return _finish_mutation(None, error, state, cleanup, cleanup["removed"] > 0)


def delete_block(block_id, role=None, guard=None):
    with _ind_mutex:
        with _locked_individual_file():
            state = _read_individual()
            error = _guard_error(state, guard)
            if error:
                return _mutation_result(False, error, state, None)
            cleanup = _prune_expired_trial_blocks(state)
            target = next((b for b in state["blocks"] if b.get("id") == block_id), None)
            if target is None:
                error = "EXPIRED_TRIAL_PRUNED" if block_id in cleanup.get("removed_ids", []) else None
                return _finish_mutation(False, error, state, cleanup, cleanup["removed"] > 0)
            if target.get("lesson_type") not in _ROLE_ALLOWED_TYPES.get(role, set()):
                return _finish_mutation(False, "FORBIDDEN", state, cleanup, cleanup["removed"] > 0)
            state["blocks"] = [b for b in state["blocks"] if b.get("id") != block_id]
            return _finish_mutation(True, None, state, cleanup, True)


def convert_block_to_regular(block_id, role, guard=None):
    try:
        from .lesson_type_utils import infer_regular_type_from_subject
    except ImportError:
        from lesson_type_utils import infer_regular_type_from_subject

    with _ind_mutex:
        with _locked_individual_file():
            state = _read_individual()
            error = _guard_error(state, guard)
            if error:
                return _mutation_result(None, error, state, None)
            cleanup = _prune_expired_trial_blocks(state)
            for index, block in enumerate(state["blocks"]):
                if block.get("id") != block_id:
                    continue
                if block.get("lesson_type") != "trial":
                    return _finish_mutation(None, "NOT_TRIAL", state, cleanup, cleanup["removed"] > 0)
                if role not in ("admin", "editor"):
                    return _finish_mutation(None, "FORBIDDEN", state, cleanup, cleanup["removed"] > 0)
                if block.get("day") in TRIAL_ONLY_DAYS:
                    return _finish_mutation(
                        None,
                        "Sunday is allowed only for trial lessons",
                        state,
                        cleanup,
                        cleanup["removed"] > 0,
                    )
                merged = dict(block)
                merged.pop("trial_dates", None)
                merged["lesson_type"] = infer_regular_type_from_subject(merged.get("subject", ""))
                state["blocks"][index] = merged
                return _finish_mutation(merged, None, state, cleanup, True)
            error = "EXPIRED_TRIAL_PRUNED" if block_id in cleanup.get("removed_ids", []) else "NOT_FOUND"
            return _finish_mutation(None, error, state, cleanup, cleanup["removed"] > 0)


def individual_column_has_blocks_outside_role(building, day, room, role):
    with _ind_mutex:
        with _locked_individual_file():
            state = _read_individual()
    return any(
        block.get("building") == building
        and block.get("day") == day
        and block.get("room") == room
        and block.get("lesson_type") not in _ROLE_ALLOWED_TYPES.get(role, set())
        for block in state.get("blocks", [])
        if isinstance(block, dict)
    )


def get_individual_state_unpruned():
    with _ind_mutex:
        with _locked_individual_file():
            return _read_individual()


def get_schedule_html_revision():
    try:
        with open(SCHEDULE_HTML_PATH, "rb") as source:
            return schedule_html_revision(source.read())
    except FileNotFoundError:
        return None


def publish_base(blocks, published_by, expected_base_revision=None, guard=None):
    # Individual, then base: the same lock order as a guarded editor generation.
    with _ind_mutex:
        with _locked_individual_file():
            state = _read_individual()
            if guard is not None:
                error = _guard_error(state, guard, check_revision=False)
                if not error and _normalize_revision(guard.get("expected_html_revision")) != _normalize_revision(
                        get_schedule_html_revision()):
                    error = "SCHEDULE_HTML_CHANGED"
                if error:
                    raise EditorWriteRejected(error)
            # Preserve the managed origin even if an outdated client labels it group.
            managed_ids = {b.get("id") for b in state["blocks"] if isinstance(b, dict)}
            for block in blocks or []:
                if (isinstance(block, dict) and block.get("lesson_type") == "group"
                        and block.get("id") and block["id"] in managed_ids):
                    raise BaseScheduleValidationError("Managed block cannot be published as group", code="MANAGED_BLOCK_IN_BASE")
            return _publish_base(blocks, published_by, expected_base_revision)


def delete_column_blocks(building, day, room, guard=None):
    with _ind_mutex:
        with _locked_individual_file():
            state = _read_individual()
            # The revision matters only when the column deletion changes managed records.
            changes_records = any((b.get("building"), b.get("day"), b.get("room")) == (building, day, room)
                                  for b in state["blocks"])
            error = _guard_error(state, guard, check_revision=changes_records)
            if error:
                return _mutation_result(0, error, state, None)
            cleanup = _prune_expired_trial_blocks(state)
            remaining = []
            removed = 0
            for block in state["blocks"]:
                if block.get("building") == building and block.get("day") == day and block.get("room") == room:
                    removed += 1
                else:
                    remaining.append(block)
            if removed:
                state["blocks"] = remaining
            return _finish_mutation(removed, None, state, cleanup, bool(removed or cleanup["removed"]))
