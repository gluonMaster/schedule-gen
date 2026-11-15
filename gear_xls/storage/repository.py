"""Transactional reads and writes of the schedule database.

Every public function takes an open connection (gear_xls.storage.db.connect) and
runs exactly one transaction. Writes compare the epoch and the record version
inside that transaction and append one change_log row per changed entity. The API
passes what the author may touch (allowed: a set of lesson types or an object with
permits(record), gear_xls.access); it is checked for the stored record and for its new
state inside the same transaction. A write may also get an occupancy check that runs in
the transaction (ROOM_OCCUPIED). Roles and HTTP mapping belong to the API layer.
prepare_dataset, dataset_counts (the mass replacement) and layer_revision are helpers
without a transaction of their own. The mark
of the last publication lives in meta and is no change of the data (no journal row).
"""
import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime

from gear_xls import lesson_rules
from gear_xls.day_constants import WEB_EDITOR_DAY_SET
from gear_xls.room_name_utils import normalize_room_name
from gear_xls.storage.db import StorageError, get_meta, read_transaction, set_meta, utc_now, write_transaction
from gear_xls.storage.records import LESSON_FIELDS, lesson_from_row, lesson_to_row, prepare_lesson
from gear_xls.storage.schema import CATALOG_KEYS

NOT_FOUND = "NOT_FOUND"
VERSION_CONFLICT = "VERSION_CONFLICT"
EPOCH_CHANGED = "EPOCH_CHANGED"
VALIDATION = "VALIDATION"
COLUMN_CHANGED = "COLUMN_CHANGED"
FORBIDDEN = "FORBIDDEN"
ROOM_OCCUPIED = "ROOM_OCCUPIED"
SYSTEM_AUTHOR = "system"
LAST_PUBLICATION = "last_publication"
# Provenance of an Excel export of this database (layer_revision).
DB_REVISION_PREFIX = "db:"

_LESSON_COLUMNS = LESSON_FIELDS + ("trial_dates", "rental_dates", "project", "comment", "metadata", "version")
_INSERT_LESSON = (
    f"INSERT INTO lessons ({', '.join(_LESSON_COLUMNS)}) "
    f"VALUES ({', '.join(':' + name for name in _LESSON_COLUMNS)})"
)
_UPDATE_LESSON = (
    "UPDATE lessons SET "
    + ", ".join(f"{name} = :{name}" for name in _LESSON_COLUMNS if name != "id")
    + " WHERE id = :id"
)


@dataclass
class WriteResult:
    value: object = None
    error: str | None = None
    message: str | None = None
    # After a refusal: the actual record (or column lessons) and its last change in the journal.
    current: object = None
    changed_by: str | None = None
    changed_at: str | None = None
    data_version: int | None = None
    # ROOM_OCCUPIED: the overlaps of the refused state (schedule_conflicts format).
    details: object = None

    @property
    def ok(self):
        return self.error is None


def _epoch(conn):
    return int(get_meta(conn, "epoch"))


def _data_version(conn):
    return conn.execute("SELECT MAX(seq) FROM change_log").fetchone()[0] or 0


def _json_or_none(value):
    return None if value is None else json.dumps(value, ensure_ascii=False, sort_keys=True)


def _log(conn, author, action, entity, entity_id, *, lesson_type=None, before=None, after=None):
    cursor = conn.execute(
        "INSERT INTO change_log (changed_at, author, action, entity, entity_id, lesson_type, before_json, after_json)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (utc_now(), author, action, entity, entity_id, lesson_type, _json_or_none(before), _json_or_none(after)),
    )
    return cursor.lastrowid


def _refusal(conn, error, *, lesson_id=None, message=None, current=None, details=None):
    row = None
    if lesson_id is not None:
        row = conn.execute(
            "SELECT author, changed_at FROM change_log WHERE entity = 'lesson' AND entity_id = ?"
            " ORDER BY seq DESC LIMIT 1",
            (lesson_id,),
        ).fetchone()
    return WriteResult(
        error=error, message=message, current=current, details=details,
        changed_by=row["author"] if row else None, changed_at=row["changed_at"] if row else None,
        data_version=_data_version(conn),
    )


def _select_lessons(conn, where="", params=()):
    return [lesson_from_row(row) for row in conn.execute(f"SELECT * FROM lessons {where} ORDER BY rowid", params)]


def _get_lesson(conn, lesson_id):
    row = conn.execute("SELECT * FROM lessons WHERE id = ?", (lesson_id,)).fetchone()
    return lesson_from_row(row) if row else None


def _insert_lesson(conn, record, version=1):
    conn.execute(_INSERT_LESSON, dict(lesson_to_row(record), version=version))


def _without_version(record):
    return {key: value for key, value in record.items() if key != "version"}


def _is_version(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _forbidden(allowed, *records):
    """True when allowed (None: no check) does not permit one of the records."""
    if allowed is None:
        return False
    permits = getattr(allowed, "permits", None)
    if permits is None:
        return any(record["lesson_type"] not in allowed for record in records)
    return not all(permits(record) for record in records)


# --- Reading -----------------------------------------------------------------

def _state(conn):
    return {
        "epoch": _epoch(conn),
        "data_version": _data_version(conn),
        "lessons": _select_lessons(conn),
        "columns": [dict(row) for row in conn.execute(
            "SELECT building, day, room FROM room_columns ORDER BY building, day, room")],
        "catalog": _select_catalog(conn),
        "last_publication": get_meta(conn, LAST_PUBLICATION),
    }


def read_state(conn):
    """Lessons, explicit columns, catalogs, epoch, data_version and the mark of the last
    publication from one snapshot."""
    with read_transaction(conn):
        return _state(conn)


def layer_revision(conn, lesson_types):
    """"db:<epoch>:<seq>" of the lessons of these types: the epoch and the last journal row
    that changed one of them (0 if none). No transaction of its own: it belongs to the
    snapshot of the caller (the Excel export, the provenance check of a replacement)."""
    kinds = sorted(lesson_types)
    seq = conn.execute(
        f"SELECT MAX(seq) FROM change_log WHERE entity = 'lesson' AND lesson_type IN ({', '.join('?' * len(kinds))})",
        kinds).fetchone()[0] or 0
    return f"{DB_REVISION_PREFIX}{_epoch(conn)}:{seq}"


def read_export_state(conn):
    """read_state plus the revisions of the group and the managed lessons of the same snapshot."""
    with read_transaction(conn):
        state = _state(conn)
        state["group_revision"] = layer_revision(conn, {"group"})
        state["managed_revision"] = layer_revision(conn, lesson_rules.MANAGED_TYPES)
        return state


def get_lesson(conn, lesson_id):
    with read_transaction(conn):
        return _get_lesson(conn, lesson_id)


def _changes(conn, since_seq):
    entities = conn.execute(
        "SELECT DISTINCT entity, entity_id FROM change_log WHERE seq > ?", (since_seq,)).fetchall()
    lessons = _select_lessons(
        conn, "WHERE id IN (SELECT entity_id FROM change_log WHERE entity = 'lesson' AND seq > ?)",
        (since_seq,))
    present = {record["id"] for record in lessons}
    deleted_columns = {}
    for row in conn.execute(
            "SELECT before_json, author, changed_at FROM change_log"
            " WHERE entity = 'column' AND action = 'delete' AND seq > ? ORDER BY seq", (since_seq,)):
        column = json.loads(row["before_json"])
        deleted_columns[_column_id(column)] = {**column, "changed_by": row["author"], "changed_at": row["changed_at"]}
    return {
        "epoch": _epoch(conn),
        "data_version": _data_version(conn),
        "lessons": lessons,
        "deleted_ids": sorted({row["entity_id"] for row in entities if row["entity"] == "lesson"} - present),
        "deleted_columns": list(deleted_columns.values()),
        "columns_changed": any(row["entity"] == "column" for row in entities),
        "catalog_changed": any(row["entity"] == "catalog" for row in entities),
        "last_publication": get_meta(conn, LAST_PUBLICATION),
    }


def changes_since(conn, since_seq):
    """What changed after since_seq: current changed lessons, deleted ids and columns (with
    who deleted them; a column may exist again later), column/catalog flags."""
    with read_transaction(conn):
        return _changes(conn, since_seq)


def read_feed(conn, since_seq):
    """changes_since plus "state" (read_state) of the same snapshot; None when nothing changed."""
    with read_transaction(conn):
        changes = _changes(conn, since_seq)
        changes["state"] = _state(conn) if changes["data_version"] != since_seq else None
        return changes


def _select_catalog(conn):
    catalog = {key: [] for key in CATALOG_KEYS}
    for row in conn.execute("SELECT catalog, value FROM catalog_items ORDER BY id"):
        catalog[row["catalog"]].append(row["value"])
    return catalog


# --- Lessons -----------------------------------------------------------------

def create_lesson(conn, lesson, *, author, epoch, today=None, allowed=None, occupancy=None):
    """New lesson with a server UUID and version 1.

    occupancy(lessons, before, after) -> overlaps: a non-empty answer refuses the write as
    ROOM_OCCUPIED; it sees all stored lessons of this transaction (before is None here).
    """
    with write_transaction(conn):
        if _epoch(conn) != epoch:
            return _refusal(conn, EPOCH_CHANGED)
        record, error = prepare_lesson(lesson)
        if not error and _forbidden(allowed, record):
            return _refusal(conn, FORBIDDEN)
        if not error:
            error = lesson_rules.expired_error(record, today or date.today())
        if error:
            return _refusal(conn, VALIDATION, message=error)
        record["id"] = str(uuid.uuid4())
        if occupancy is not None:
            overlaps = occupancy(_select_lessons(conn), None, record)
            if overlaps:
                return _refusal(conn, ROOM_OCCUPIED, details=overlaps)
        _insert_lesson(conn, record)
        record["version"] = 1
        seq = _log(conn, author, "create", "lesson", record["id"], lesson_type=record["lesson_type"], after=record)
    return WriteResult(value=record, data_version=seq)


def update_lesson(conn, lesson_id, changes, *, expected_version, author, epoch, today=None, allowed=None,
                  occupancy=None):
    """Merge changed fields into the current record and store it as version + 1.

    occupancy: as in create_lesson, with the stored record as before; an unchanged save skips it.
    """
    if not isinstance(changes, dict) or not _is_version(expected_version):
        return WriteResult(error=VALIDATION, message="changes and expected_version required")
    if "id" in changes or "version" in changes:
        return WriteResult(error=VALIDATION, message="id and version cannot be changed")
    with write_transaction(conn):
        if _epoch(conn) != epoch:
            return _refusal(conn, EPOCH_CHANGED)
        current = _get_lesson(conn, lesson_id)
        if current is None:
            return _refusal(conn, NOT_FOUND, lesson_id=lesson_id)
        if _forbidden(allowed, current):
            return _refusal(conn, FORBIDDEN, current=current)
        if current["version"] != expected_version:
            return _refusal(conn, VERSION_CONFLICT, lesson_id=lesson_id, current=current)
        # The type rule comes first: a refused type change explains itself, not by the fields
        # that only the old type has (a project key, booking dates).
        new_type = changes.get("lesson_type", current["lesson_type"])
        error = lesson_rules.type_change_error(
            current["lesson_type"], new_type.strip() if isinstance(new_type, str) else new_type)
        record = None
        if not error:
            record, error = prepare_lesson(dict(_without_version(current), **changes))
        if not error and _forbidden(allowed, record):
            return _refusal(conn, FORBIDDEN, current=current)
        if not error:
            error = lesson_rules.expired_error(record, today or date.today())
        if error:
            return _refusal(conn, VALIDATION, lesson_id=lesson_id, message=error, current=current)
        record["id"] = lesson_id
        if record == _without_version(current):
            return WriteResult(value=current, data_version=_data_version(conn))
        if occupancy is not None:
            overlaps = occupancy(_select_lessons(conn), current, record)
            if overlaps:
                return _refusal(conn, ROOM_OCCUPIED, lesson_id=lesson_id, current=current, details=overlaps)
        record["version"] = current["version"] + 1
        conn.execute(_UPDATE_LESSON, dict(lesson_to_row(record), version=record["version"]))
        seq = _log(conn, author, "update", "lesson", lesson_id, lesson_type=record["lesson_type"],
                   before=current, after=record)
    return WriteResult(value=record, data_version=seq)


def delete_lesson(conn, lesson_id, *, expected_version, author, epoch, allowed=None):
    if not _is_version(expected_version):
        return WriteResult(error=VALIDATION, message="expected_version required")
    with write_transaction(conn):
        if _epoch(conn) != epoch:
            return _refusal(conn, EPOCH_CHANGED)
        current = _get_lesson(conn, lesson_id)
        if current is None:
            return _refusal(conn, NOT_FOUND, lesson_id=lesson_id)
        if _forbidden(allowed, current):
            return _refusal(conn, FORBIDDEN, current=current)
        if current["version"] != expected_version:
            return _refusal(conn, VERSION_CONFLICT, lesson_id=lesson_id, current=current)
        conn.execute("DELETE FROM lessons WHERE id = ?", (lesson_id,))
        seq = _log(conn, author, "delete", "lesson", lesson_id, lesson_type=current["lesson_type"], before=current)
    return WriteResult(value=current, data_version=seq)


def trial_cleanup_due(conn, min_interval):
    """True when the last trial cleanup is older than min_interval (a timedelta) or never ran."""
    last = get_meta(conn, "last_trial_cleanup_at")
    return not last or datetime.fromisoformat(utc_now()) - datetime.fromisoformat(last) >= min_interval


def prune_expired_trials(conn, *, today=None, author=SYSTEM_AUTHOR, min_interval=None):
    """Delete every trial and dated project booking whose dates have all passed (rentals keep
    their past dates); value = removed ids.

    With min_interval the cleanup is skipped (value None) unless trial_cleanup_due.
    The check runs inside the write transaction, so concurrent callers clean once.
    """
    today = today or date.today()
    with write_transaction(conn):
        if min_interval is not None and not trial_cleanup_due(conn, min_interval):
            return WriteResult(value=None, data_version=_data_version(conn))
        expired = [record for record in _select_lessons(conn, "WHERE lesson_type IN ('trial', 'project')")
                   if lesson_rules.is_expired(record, today)]
        for record in expired:
            conn.execute("DELETE FROM lessons WHERE id = ?", (record["id"],))
            _log(conn, author, "delete", "lesson", record["id"], lesson_type=record["lesson_type"], before=record)
        set_meta(conn, "last_trial_cleanup_at", utc_now())
        return WriteResult(value=[record["id"] for record in expired], data_version=_data_version(conn))


def mark_publication(conn, mark):
    """Store the mark of the last publication ({published_at, published_by, data_version, ...})."""
    with write_transaction(conn):
        set_meta(conn, LAST_PUBLICATION, mark)


# --- Columns -----------------------------------------------------------------

def _normalize_column(building, day, room):
    building = str(building or "").strip()
    day = str(day or "").strip()
    room = normalize_room_name(room, building)
    if not building or not day or not room:
        return None, "building, day, room required"
    if day not in WEB_EDITOR_DAY_SET:
        return None, "Invalid day"
    return {"building": building, "day": day, "room": room}, None


def _column_id(column):
    return f"{column['building']}|{column['day']}|{column['room']}"


def add_column(conn, building, day, room, *, author, epoch):
    """Store an explicit (possibly empty) column; value = {column, added}."""
    column, error = _normalize_column(building, day, room)
    if error:
        return WriteResult(error=VALIDATION, message=error)
    with write_transaction(conn):
        if _epoch(conn) != epoch:
            return _refusal(conn, EPOCH_CHANGED)
        cursor = conn.execute(
            "INSERT OR IGNORE INTO room_columns (building, day, room) VALUES (:building, :day, :room)", column)
        if cursor.rowcount == 0:
            return WriteResult(value={"column": column, "added": False}, data_version=_data_version(conn))
        seq = _log(conn, author, "create", "column", _column_id(column), after=column)
    return WriteResult(value={"column": column, "added": True}, data_version=seq)


def delete_column(conn, building, day, room, *, expected_lessons, author, epoch, allowed=None):
    """Delete the explicit column and exactly the lessons the caller saw in it.

    expected_lessons: [{id, version}] of every lesson in the column. Any other
    composition gives COLUMN_CHANGED, a lesson outside allowed FORBIDDEN, both
    with the current lessons; nothing is deleted then.
    """
    column, error = _normalize_column(building, day, room)
    try:
        expected = {(item["id"], item["version"]) for item in expected_lessons}
    except (TypeError, KeyError):
        error = error or "expected_lessons must list {id, version}"
    if error:
        return WriteResult(error=VALIDATION, message=error)
    with write_transaction(conn):
        if _epoch(conn) != epoch:
            return _refusal(conn, EPOCH_CHANGED)
        lessons = _select_lessons(conn, "WHERE building = :building AND day = :day AND room = :room", column)
        if _forbidden(allowed, *lessons):
            return _refusal(conn, FORBIDDEN, current=lessons)
        if {(record["id"], record["version"]) for record in lessons} != expected:
            return _refusal(conn, COLUMN_CHANGED, current=lessons)
        explicit = conn.execute(
            "DELETE FROM room_columns WHERE building = :building AND day = :day AND room = :room", column).rowcount
        if not explicit and not lessons:
            return _refusal(conn, NOT_FOUND)
        for record in lessons:
            conn.execute("DELETE FROM lessons WHERE id = ?", (record["id"],))
            _log(conn, author, "delete", "lesson", record["id"], lesson_type=record["lesson_type"], before=record)
        # Logged also for a column that only its lessons made: the feed tells the other
        # pages which column was deleted.
        _log(conn, author, "delete", "column", _column_id(column), before=column)
        return WriteResult(value={"column": column, "deleted_ids": [record["id"] for record in lessons]},
                           data_version=_data_version(conn))


# --- Catalogs ----------------------------------------------------------------

def add_catalog_item(conn, catalog, value, *, author):
    """Add a catalog value unless it exists ignoring case; value = {added}."""
    if catalog not in CATALOG_KEYS:
        return WriteResult(error=VALIDATION, message=f"Unknown catalog: {catalog}")
    value = value.strip() if isinstance(value, str) else ""
    if not value or "\n" in value or "\r" in value:
        return WriteResult(error=VALIDATION, message="value must be a non-empty single line")
    with write_transaction(conn):
        cursor = conn.execute(
            "INSERT OR IGNORE INTO catalog_items (catalog, value, value_key) VALUES (?, ?, ?)",
            (catalog, value, value.casefold()))
        if cursor.rowcount == 0:
            return WriteResult(value={"added": False}, data_version=_data_version(conn))
        seq = _log(conn, author, "create", "catalog", f"{catalog}:{value.casefold()}",
                   after={"catalog": catalog, "value": value})
    return WriteResult(value={"added": True}, data_version=seq)


# --- Mass replacement (restore, optimizer result, new schedule) ------------------

def dataset_counts(conn):
    """Numbers of lessons (also by type), explicit columns and catalog values."""
    types = dict(conn.execute("SELECT lesson_type, COUNT(*) FROM lessons GROUP BY lesson_type ORDER BY lesson_type"))
    return {
        "lessons": sum(types.values()),
        "lesson_types": types,
        "columns": conn.execute("SELECT COUNT(*) FROM room_columns").fetchone()[0],
        "catalog_items": conn.execute("SELECT COUNT(*) FROM catalog_items").fetchone()[0],
    }


def prepare_dataset(dataset, lesson_types=None):
    """(prepared, None) or (None, error) for {lessons?, columns?, catalog?} of a mass replacement.

    Lessons pass the storage rules and keep their id and version (new ones get a UUID and
    version 1); with lesson_types every lesson must be of those types. Columns are
    normalized, catalog values deduplicated ignoring case. A missing part stays None.
    """
    if not isinstance(dataset, dict):
        return None, "dataset must be an object"
    prepared = {"lessons": None, "columns": None, "catalog": None}
    if dataset.get("lessons") is not None:
        prepared["lessons"] = []
        seen = set()
        for index, data in enumerate(dataset["lessons"]):
            record, error = prepare_lesson(data)
            if error:
                return None, f"lesson {index}: {error}"
            version = data.get("version", 1)
            if not _is_version(version) or version < 1:
                return None, f"lesson {index}: version invalid"
            if lesson_types is not None and record["lesson_type"] not in lesson_types:
                return None, f"lesson {index}: lesson_type {record['lesson_type']} is not replaced"
            record["id"] = str(record.get("id") or "").strip() or str(uuid.uuid4())
            if record["id"] in seen:
                return None, f"lesson {index}: duplicate id {record['id']}"
            seen.add(record["id"])
            record["version"] = version
            prepared["lessons"].append(record)
    if dataset.get("columns") is not None:
        columns = {}
        for index, item in enumerate(dataset["columns"]):
            item = item if isinstance(item, dict) else {}
            column, error = _normalize_column(item.get("building"), item.get("day"), item.get("room"))
            if error:
                return None, f"column {index}: {error}"
            columns.setdefault(_column_id(column), column)
        prepared["columns"] = list(columns.values())
    if dataset.get("catalog") is not None:
        catalog = dataset["catalog"]
        unknown = sorted(set(catalog) - set(CATALOG_KEYS)) if isinstance(catalog, dict) else ["catalog"]
        if unknown:
            return None, f"Unknown catalog: {unknown[0]}"
        prepared["catalog"] = {}
        for key in CATALOG_KEYS:
            values = {}
            for value in catalog.get(key) or []:
                value = value.strip() if isinstance(value, str) else ""
                if not value or "\n" in value or "\r" in value:
                    return None, f"catalog {key}: value must be a non-empty single line"
                values.setdefault(value.casefold(), value)
            prepared["catalog"][key] = list(values.values())
    return prepared, None


def replace_dataset(conn, dataset, *, author, reason, lesson_types=None, details=None, before_replace=None):
    """Replace lessons, explicit columns and / or catalogs in one write transaction.

    dataset: {lessons?, columns?, catalog?} (prepare_dataset); a missing part is kept.
    With lesson_types only lessons of those types are deleted and inserted. The epoch
    grows by one and one journal row "replace" / "dataset" (entity_id = reason) records
    the counts before and after with details. before_replace(conn) runs inside the
    transaction before the first change, so it sees exactly the state being replaced
    and no other write can come between (a safety backup); its result dict goes to the
    journal row too. Any exception rolls everything back. value = {epoch, before, after}.
    """
    prepared, error = prepare_dataset(dataset, lesson_types)
    if error:
        return WriteResult(error=VALIDATION, message=error)
    with write_transaction(conn):
        epoch = _epoch(conn)
        before = {"epoch": epoch, "data_version": _data_version(conn), **dataset_counts(conn)}
        extra = before_replace(conn) if before_replace else None
        if prepared["lessons"] is not None:
            if lesson_types is None:
                conn.execute("DELETE FROM lessons")
            else:
                kinds = sorted(lesson_types)
                conn.execute(f"DELETE FROM lessons WHERE lesson_type IN ({', '.join('?' * len(kinds))})", kinds)
            for record in prepared["lessons"]:
                _insert_lesson(conn, record, version=record["version"])
        if prepared["columns"] is not None:
            conn.execute("DELETE FROM room_columns")
            conn.executemany("INSERT INTO room_columns (building, day, room) VALUES (:building, :day, :room)",
                             prepared["columns"])
        if prepared["catalog"] is not None:
            conn.execute("DELETE FROM catalog_items")
            conn.executemany(
                "INSERT INTO catalog_items (catalog, value, value_key) VALUES (?, ?, ?)",
                [(key, value, value.casefold()) for key, values in prepared["catalog"].items() for value in values])
        set_meta(conn, "epoch", epoch + 1)
        after = {"epoch": epoch + 1, **dataset_counts(conn), **(details or {}), **(extra or {})}
        seq = _log(conn, author, "replace", "dataset", reason, before=before, after=after)
    return WriteResult(value={"epoch": epoch + 1, "before": before, "after": after}, data_version=seq)


# --- Initial fill ------------------------------------------------------------

def load_initial_dataset(conn, lessons, columns, catalog, *, migration_info):
    """Fill a new, empty database (migration): ids are kept, version 1, no journal rows."""
    with write_transaction(conn):
        for table in ("lessons", "room_columns", "catalog_items", "change_log"):
            if conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                raise StorageError(f"База не пуста: таблица {table}")
        for record in lessons:
            _insert_lesson(conn, record)
        conn.executemany(
            "INSERT INTO room_columns (building, day, room) VALUES (:building, :day, :room)", columns)
        conn.executemany(
            "INSERT INTO catalog_items (catalog, value, value_key) VALUES (?, ?, ?)",
            [(key, value, value.casefold()) for key in CATALOG_KEYS for value in catalog.get(key, [])])
        set_meta(conn, "migration", migration_info)
