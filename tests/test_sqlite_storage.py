"""SQLite storage layer: schema, versions, epoch, journal, concurrency.

The storage modules take database paths explicitly and read no project paths at
import time, so these tests never touch the working copy.
"""
import json
import sqlite3
import sys
import threading
import time
from datetime import date
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from gear_xls.storage import db, repository  # noqa: E402
from gear_xls.storage.schema import SCHEMA_VERSION  # noqa: E402

TODAY = date(2026, 10, 21)


def lesson(**updates):
    return {"lesson_type": "individual", "building": "Villa", "day": "Mo", "room": "V1.01",
            "start_time": "10:00", "end_time": "11:00", "subject": "Ind. Mathe", "teacher": "T",
            "students": "S", "color": "rgb(255, 251, 211)", **updates}


@pytest.fixture
def db_path(tmp_path):
    path = str(tmp_path / "schedgen.sqlite3")
    db.connect(path, create=True).close()
    return path


@pytest.fixture
def conn(db_path):
    with db.open_db(db_path) as connection:
        yield connection


def journal(conn):
    return [dict(row) for row in conn.execute("SELECT * FROM change_log ORDER BY seq")]


def create(conn, **updates):
    result = repository.create_lesson(conn, lesson(**updates), author="admin1", epoch=1, today=TODAY)
    assert result.ok, result.message
    return result.value


def test_schema_created_once_and_reopened(tmp_path, db_path):
    with db.open_db(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
        assert db.integrity_check(conn) == ["ok"]
        state = repository.read_state(conn)
        created_at = db.get_meta(conn, "created_at")
    assert (state["epoch"], state["data_version"], state["lessons"], state["columns"]) == (1, 0, [], [])
    assert set(state["catalog"]) == {"subjects", "groups", "teachers", "rooms_Villa", "rooms_Kolibri"}
    with db.open_db(db_path) as conn:  # reopening migrates nothing again
        assert db.get_meta(conn, "created_at") == created_at
    with pytest.raises(db.StorageError):
        db.connect(str(tmp_path / "missing.sqlite3"))
    with db.open_db(db_path) as conn:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    with pytest.raises(db.StorageError):
        db.connect(db_path)


def test_crud_versions_and_journal(conn):
    created = create(conn)
    assert created["version"] == 1 and created["room"] == "1.01" and created["color"] == "#fffbd3"
    updated = repository.update_lesson(conn, created["id"], {"start_time": "10:30", "end_time": "11:15"},
                                       expected_version=1, author="editor1", epoch=1, today=TODAY)
    assert updated.ok and updated.value["version"] == 2 and updated.value["start_time"] == "10:30"
    deleted = repository.delete_lesson(conn, created["id"], expected_version=2, author="admin1", epoch=1)
    assert deleted.ok

    rows = journal(conn)
    assert [(r["action"], r["author"], r["entity_id"], r["lesson_type"]) for r in rows] == [
        ("create", "admin1", created["id"], "individual"),
        ("update", "editor1", created["id"], "individual"),
        ("delete", "admin1", created["id"], "individual")]
    assert rows[0]["before_json"] is None and json.loads(rows[0]["after_json"])["version"] == 1
    assert json.loads(rows[1]["before_json"])["start_time"] == "10:00"
    assert json.loads(rows[1]["after_json"])["start_time"] == "10:30"
    assert json.loads(rows[2]["before_json"])["version"] == 2 and rows[2]["after_json"] is None
    assert all(r["changed_at"].endswith("+00:00") for r in rows)
    assert repository.read_state(conn)["data_version"] == rows[-1]["seq"] == deleted.data_version

    other = create(conn, lesson_type="rental", subject="", rental_dates=["2026-10-26", "2026-10-26"])
    assert other["subject"] == "Vermietung" and other["rental_dates"] == ["2026-10-26"]
    changes = repository.changes_since(conn, rows[0]["seq"])
    assert [record["id"] for record in changes["lessons"]] == [other["id"]]
    assert changes["deleted_ids"] == [created["id"]]
    assert not changes["columns_changed"] and not changes["catalog_changed"]


def test_version_epoch_and_not_found_refusals(conn):
    record = create(conn)
    first = repository.update_lesson(conn, record["id"], {"room": "1.02"}, expected_version=1,
                                     author="editor1", epoch=1, today=TODAY)
    stale = repository.update_lesson(conn, record["id"], {"room": "1.03"}, expected_version=1,
                                     author="admin1", epoch=1, today=TODAY)
    assert first.ok and stale.error == repository.VERSION_CONFLICT
    assert stale.current["room"] == "1.02" and stale.current["version"] == 2
    assert stale.changed_by == "editor1" and stale.changed_at
    assert repository.delete_lesson(conn, record["id"], expected_version=1, author="admin1",
                                    epoch=1).error == repository.VERSION_CONFLICT

    with db.write_transaction(conn):
        db.set_meta(conn, "epoch", 2)
    for result in (
            repository.create_lesson(conn, lesson(), author="admin1", epoch=1, today=TODAY),
            repository.update_lesson(conn, record["id"], {"room": "1.04"}, expected_version=2, author="admin1",
                                     epoch=1, today=TODAY),
            repository.delete_lesson(conn, record["id"], expected_version=2, author="admin1", epoch=1),
            repository.add_column(conn, "Villa", "Mo", "1.09", author="admin1", epoch=1)):
        assert result.error == repository.EPOCH_CHANGED
    assert repository.get_lesson(conn, record["id"])["room"] == "1.02"

    assert repository.delete_lesson(conn, record["id"], expected_version=2, author="organizer1", epoch=2).ok
    gone = repository.update_lesson(conn, record["id"], {"room": "1.05"}, expected_version=2, author="admin1",
                                    epoch=2, today=TODAY)
    assert gone.error == repository.NOT_FOUND and gone.changed_by == "organizer1"
    assert len(journal(conn)) == 3


@pytest.mark.parametrize("updates,message", [
    ({"lesson_type": "group", "day": "So"}, "Sunday"),
    ({"day": "So"}, "Sunday"),
    ({"lesson_type": "rental", "day": "So", "rental_dates": []}, "Sunday rental"),
    ({"lesson_type": "trial", "trial_dates": ["2026-10-19"]}, "today or a future date"),
    ({"lesson_type": "trial", "trial_dates": ["2026-10-27"]}, "not matching"),
    ({"lesson_type": "group", "room": ""}, "room required"),
    ({"start_time": "9:00"}, "start_time invalid"),
    ({"end_time": "09:59"}, "after"),
    ({"color": "red"}, "color invalid"),
    ({"unknown": 1}, "unknown field"),
])
def test_validation_rules(conn, updates, message):
    result = repository.create_lesson(conn, lesson(**updates), author="admin1", epoch=1, today=TODAY)
    assert result.error == repository.VALIDATION and message in result.message
    assert journal(conn) == []


def test_type_changes_and_trial_conversion(conn):
    rental = create(conn, lesson_type="rental")
    group = create(conn, lesson_type="group", teacher="", students="")
    trial = create(conn, lesson_type="trial", trial_dates=["2026-10-26"])
    for record, new_type in ((rental, "individual"), (group, "individual"), (trial, "group")):
        result = repository.update_lesson(conn, record["id"], {"lesson_type": new_type}, expected_version=1,
                                          author="admin1", epoch=1, today=TODAY)
        assert result.error == repository.VALIDATION and "cannot be changed" in result.message
    converted = repository.update_lesson(conn, trial["id"], {"lesson_type": "nachhilfe"}, expected_version=1,
                                         author="editor1", epoch=1, today=TODAY)
    assert converted.ok and "trial_dates" not in converted.value
    unchanged = repository.update_lesson(conn, group["id"], {"room": "1.01"}, expected_version=1,
                                         author="admin1", epoch=1, today=TODAY)
    assert unchanged.ok and unchanged.value["version"] == 1


def test_exception_inside_transaction_leaves_no_record_and_no_journal(conn, monkeypatch):
    original_log = repository._log

    def log_then_fail(*args, **kwargs):
        original_log(*args, **kwargs)
        raise RuntimeError("crash after the journal row")

    monkeypatch.setattr(repository, "_log", log_then_fail)
    with pytest.raises(RuntimeError):
        repository.create_lesson(conn, lesson(), author="admin1", epoch=1, today=TODAY)
    assert repository.read_state(conn)["lessons"] == [] and journal(conn) == []
    assert not conn.in_transaction


def test_concurrent_writers_wait_and_lose_nothing(db_path):
    holder = db.connect(db_path)
    holder.execute("BEGIN IMMEDIATE")  # another writer holds the lock for a moment
    barrier = threading.Barrier(3)
    results, errors = [], []

    def writer(name):
        try:
            with db.open_db(db_path) as conn:
                barrier.wait()
                for index in range(10):
                    result = repository.create_lesson(conn, lesson(subject=f"{name} {index}"), author=name,
                                                      epoch=1, today=TODAY)
                    results.append(result)
        except Exception as exc:  # surfaced by the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(name,)) for name in ("admin1", "editor1")]
    for thread in threads:
        thread.start()
    barrier.wait()
    time.sleep(0.3)
    holder.execute("COMMIT")
    holder.close()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == [] and len(results) == 20 and all(result.ok for result in results)
    with db.open_db(db_path) as conn:
        assert len(repository.read_state(conn)["lessons"]) == 20
        seqs = [row["seq"] for row in journal(conn)]
    assert sorted(result.data_version for result in results) == seqs == list(range(1, 21))


def test_concurrent_catalog_add_keeps_one_value(db_path):
    barrier = threading.Barrier(2)
    results = []

    def add(value):
        with db.open_db(db_path) as conn:
            barrier.wait()
            results.append(repository.add_catalog_item(conn, "teachers", value, author="admin1"))

    threads = [threading.Thread(target=add, args=(value,)) for value in ("Mustermann Jörg", "MUSTERMANN JÖRG")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(result.value["added"] for result in results) == [False, True]
    with db.open_db(db_path) as conn:
        assert len(repository.read_state(conn)["catalog"]["teachers"]) == 1
        assert len(journal(conn)) == 1
        with pytest.raises(sqlite3.IntegrityError):  # the schema itself refuses a case variant
            conn.execute("INSERT INTO catalog_items (catalog, value, value_key) VALUES ('teachers', 'x', ?)",
                         ("mustermann jörg",))


def test_expired_trial_cleanup_is_journaled(conn):
    keep = create(conn, lesson_type="trial", trial_dates=["2026-10-26", "2026-11-02"])
    expiring = create(conn, lesson_type="trial", trial_dates=["2026-10-26"])
    regular = create(conn)
    seq = repository.read_state(conn)["data_version"]

    result = repository.prune_expired_trials(conn, today=date(2026, 10, 27))
    assert result.ok and result.value == [expiring["id"]]
    assert [r["id"] for r in repository.read_state(conn)["lessons"]] == [keep["id"], regular["id"]]
    last = journal(conn)[-1]
    assert (last["author"], last["action"], last["entity_id"], last["lesson_type"]) == (
        "system", "delete", expiring["id"], "trial")
    assert repository.changes_since(conn, seq)["deleted_ids"] == [expiring["id"]]
    assert db.get_meta(conn, "last_trial_cleanup_at")
    assert repository.prune_expired_trials(conn, today=date(2026, 10, 27)).value == []


def test_columns_add_and_delete_with_expected_composition(conn):
    added = repository.add_column(conn, "Villa", "Di", "V2.05", author="admin1", epoch=1)
    assert added.ok and added.value == {"column": {"building": "Villa", "day": "Di", "room": "2.05"}, "added": True}
    assert repository.add_column(conn, "Villa", "Di", "2.05", author="admin1", epoch=1).value["added"] is False
    record = create(conn, day="Di", room="2.05")

    stale = repository.delete_column(conn, "Villa", "Di", "2.05", expected_lessons=[], author="admin1", epoch=1)
    assert stale.error == repository.COLUMN_CHANGED and [r["id"] for r in stale.current] == [record["id"]]
    deleted = repository.delete_column(conn, "Villa", "Di", "2.05", author="admin1", epoch=1,
                                       expected_lessons=[{"id": record["id"], "version": 1}])
    assert deleted.ok and deleted.value["deleted_ids"] == [record["id"]]
    state = repository.read_state(conn)
    assert state["columns"] == [] and state["lessons"] == []
    assert [(r["action"], r["entity"]) for r in journal(conn)] == [
        ("create", "column"), ("create", "lesson"), ("delete", "lesson"), ("delete", "column")]
    changes = repository.changes_since(conn, 0)
    assert changes["columns_changed"]
    keys = ("building", "day", "room", "changed_by")
    assert [{key: column[key] for key in keys} for column in changes["deleted_columns"]] == [
        {"building": "Villa", "day": "Di", "room": "2.05", "changed_by": "admin1"}]

    # A column that only its lessons made is reported as deleted too.
    implicit = create(conn, day="Mi", room="1.07")
    seq = repository.read_state(conn)["data_version"]
    assert repository.delete_column(conn, "Villa", "Mi", "1.07", author="admin1", epoch=1,
                                    expected_lessons=[{"id": implicit["id"], "version": 1}]).ok
    assert [(c["day"], c["room"]) for c in repository.changes_since(conn, seq)["deleted_columns"]] == [("Mi", "1.07")]


def test_schema_v1_journal_is_rebuilt_for_mass_replacement(tmp_path):
    from gear_xls.storage import schema

    # A v1 file with journal rows; seq 5 was the last number although its row is gone.
    path = str(tmp_path / "v1.sqlite3")
    old = sqlite3.connect(path, isolation_level=None)
    old.execute("BEGIN")
    schema.migrate_step(old, 1, "2026-10-21T00:00:00+00:00")
    old.executemany("INSERT INTO change_log (seq, changed_at, author, action, entity, entity_id)"
                    " VALUES (?, 't', 'a', 'create', 'catalog', ?)", [(1, "x"), (5, "y")])
    old.execute("DELETE FROM change_log WHERE seq = 5")
    old.execute("PRAGMA user_version = 1")
    old.execute("COMMIT")
    old.close()
    with db.open_db(path) as conn:  # v1 -> v2 on open
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert [row["seq"] for row in journal(conn)] == [1]
        result = repository.replace_dataset(conn, {"columns": []}, author="admin1", reason="restore")
        assert result.ok and result.data_version == 6
        row = journal(conn)[-1]
        assert (row["action"], row["entity"], row["entity_id"]) == ("replace", "dataset", "restore")
        assert db.integrity_check(conn) == ["ok"]


def test_replace_dataset_by_types_keeps_other_lessons(conn):
    kept = create(conn)
    group = create(conn, lesson_type="group", subject="Mathe", students="2A", room="1.02")
    new_group = {**lesson(lesson_type="group", subject="Kunst", students="3B", room="1.03"), "version": 4}
    result = repository.replace_dataset(conn, {"lessons": [new_group]}, author="admin1", reason="optimizer",
                                        lesson_types={"group"})
    assert result.ok and result.value["epoch"] == 2
    state = repository.read_state(conn)
    assert [record["id"] for record in state["lessons"]][0] == kept["id"]
    assert group["id"] not in {record["id"] for record in state["lessons"]}
    replaced = state["lessons"][1]
    assert (replaced["subject"], replaced["version"], replaced["room"]) == ("Kunst", 4, "1.03")
    refused = repository.replace_dataset(conn, {"lessons": [lesson()]}, author="admin1", reason="optimizer",
                                         lesson_types={"group"})
    assert refused.error == repository.VALIDATION and repository.read_state(conn)["epoch"] == 2
