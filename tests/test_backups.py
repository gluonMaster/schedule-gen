"""Backups (format v2) and restore of the schedule database through the admin API."""
import hashlib
import io
import json
import sqlite3
import threading
import zipfile
from datetime import date, datetime, timedelta, timezone

import pytest

from conftest import NEXT_DATE, lesson
from gear_xls import backup_manager, schedule_view
from gear_xls.storage import repository
from gear_xls.storage.db import get_meta
from gear_xls.storage.schema import SCHEMA_VERSION


@pytest.fixture
def api(schedule_api, monkeypatch):
    monkeypatch.setattr(backup_manager, "_daily_done", {})
    monkeypatch.setattr(backup_manager, "_daily_retry_at", {})
    schedule_api.admin = schedule_api.client("admin_one", "admin")
    return schedule_api


def fill(api):
    """Lessons of every kind, an explicit empty column and catalog values."""
    api.seed(lesson("group", room="1.02"))
    api.seed(lesson("rental", day="So", rental_dates=[NEXT_DATE["So"]], students="Verein & Co"))
    api.seed(lesson("trial", day="Di"))
    api.seed(lesson("individual", room="0.08", metadata={"note": "keep"}))
    with api.conn() as conn:
        assert api.repository.add_column(conn, "Kolibri", "Mi", "0.3", author="seed", epoch=1).ok
        assert api.repository.add_catalog_item(conn, "teachers", "Müller Jörg", author="seed").ok
    return api.state()


def create(api, comment=""):
    response = api.admin.post("/api/backups", json={"comment": comment})
    assert response.status_code == 200, response.json
    return response.json["backup"]


def archive_db(backup_id, tmp_path):
    """(manifest, read_state of the archived database)."""
    path = backup_manager.get_backup_path(backup_id)
    with zipfile.ZipFile(path) as archive:
        assert sorted(archive.namelist()) == ["manifest.json", "schedgen.sqlite3"]
        manifest = json.loads(archive.read("manifest.json"))
        db_file = tmp_path / f"{backup_id}.sqlite3"
        db_file.write_bytes(archive.read("schedgen.sqlite3"))
    conn = sqlite3.connect(db_file, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        return manifest, repository.read_state(conn)
    finally:
        conn.close()


def upload(api, data, name="copy.zip"):
    return api.admin.post("/api/backups/upload", data={"file": (io.BytesIO(data), name)},
                          content_type="multipart/form-data")


def zip_bytes(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def test_backup_is_a_consistent_snapshot_with_its_manifest(api, tmp_path):
    state = fill(api)
    # Another writer holds the database lock with an unsaved lesson: the copy neither waits
    # for it nor contains it.
    with api.conn() as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE lessons SET subject = 'uncommitted'")
        backup = create(api, comment="vor Ferien")
        writer.execute("ROLLBACK")
    manifest, archived = archive_db(backup["id"], tmp_path)
    assert archived == state
    assert {key: manifest[key] for key in ("schema", "schema_version", "backup_kind", "comment", "created_by",
                                           "epoch", "data_version", "db_schema_version")} == {
        "schema": "schedgen.web_editor_backup", "schema_version": 2, "backup_kind": "manual",
        "comment": "vor Ferien", "created_by": "admin_one", "epoch": 1, "data_version": state["data_version"],
        "db_schema_version": SCHEMA_VERSION}
    assert manifest["counts"] == {"lessons": 4, "columns": 1, "catalog_items": 1, "lesson_types": {
        "group": 1, "individual": 1, "rental": 1, "trial": 1}}
    with zipfile.ZipFile(backup_manager.get_backup_path(backup["id"])) as archive:
        data = archive.read("schedgen.sqlite3")
    assert manifest["files"] == [{"path": "schedgen.sqlite3", "sha256": hashlib.sha256(data).hexdigest(),
                                  "size": len(data)}]
    listed = api.admin.get("/api/backups").json["backups"]
    assert [(item["id"], item["valid"], item["counts"]["lessons"]) for item in listed] == [(backup["id"], True, 4)]
    download = api.admin.get(backup["download_url"])
    assert download.status_code == 200 and download.data == open(backup_manager.get_backup_path(backup["id"]),
                                                                  "rb").read()


def test_restore_replaces_data_raises_epoch_and_keeps_a_safety_copy(api, tmp_path):
    before = fill(api)
    backup = create(api)
    individual = next(item for item in before["lessons"] if item["lesson_type"] == "individual")
    group = next(item for item in before["lessons"] if item["lesson_type"] == "group")
    editor = api.client("editor_one", "editor")
    assert editor.patch(f"/api/lessons/{individual['id']}",
                        json={"epoch": 1, "expected_version": 1, "changes": {"start_time": "10:30"}}).status_code == 200
    assert api.admin.delete(f"/api/lessons/{group['id']}", json={"epoch": 1, "expected_version": 1}).status_code == 200
    assert api.admin.post("/api/columns", json={"epoch": 1, "building": "Villa", "day": "Fr", "room": "2.05"}).json["added"]
    changed = api.state()

    response = api.admin.post(f"/api/backups/{backup['id']}/restore", json={"confirm": True})
    assert response.status_code == 200, response.json
    result = response.json
    after = api.state()
    assert {key: after[key] for key in ("lessons", "columns", "catalog")} == {
        key: before[key] for key in ("lessons", "columns", "catalog")}
    assert after["epoch"] == 2 and after["data_version"] == changed["data_version"] + 1 == result["data_version"]

    safety_id = result["safety_backup"]["id"]
    manifest, safety = archive_db(safety_id, tmp_path)
    assert manifest["backup_kind"] == "safety" and safety == changed
    row = api.journal()[-1]
    assert (row["action"], row["entity"], row["entity_id"], row["author"]) == ("replace", "dataset", "restore",
                                                                               "admin_one")
    assert json.loads(row["after_json"])["restored_from"] == backup["id"]
    assert json.loads(row["after_json"])["safety_backup_id"] == safety_id
    assert json.loads(row["before_json"])["epoch"] == 1


def test_client_with_the_old_epoch_reloads_and_its_write_is_refused(api):
    record = fill(api)["lessons"][0]
    backup = create(api)
    editor = api.client("editor_one", "editor")
    since = editor.get("/api/changes?since=0&epoch=1").json["data_version"]
    assert api.admin.post(f"/api/backups/{backup['id']}/restore", json={"confirm": True}).status_code == 200

    feed = editor.get(f"/api/changes?since={since}&epoch=1").json
    assert feed["reload_required"] is True and feed["epoch"] == 2
    write = editor.patch(f"/api/lessons/{record['id']}",
                         json={"epoch": 1, "expected_version": 1, "changes": {"teacher": "Neu"}})
    assert write.status_code == 409 and write.json["code"] == "EPOCH_CHANGED"
    assert api.admin.get("/api/schedule").json["epoch"] == 2


def test_failure_in_the_middle_of_a_restore_changes_nothing(api, monkeypatch):
    fill(api)
    backup = create(api)
    api.seed(lesson("individual", room="1.05"))
    before, journal = api.state(), api.journal()
    original_insert = api.repository._insert_lesson
    inserted = []

    def insert_then_fail(conn, record, version=1):
        original_insert(conn, record, version)
        inserted.append(record["id"])
        if len(inserted) == 2:
            raise RuntimeError("disk gone")

    monkeypatch.setattr(api.repository, "_insert_lesson", insert_then_fail)
    response = api.admin.post(f"/api/backups/{backup['id']}/restore", json={"confirm": True})
    assert response.status_code == 500 and response.json["code"] == "RESTORE_FAILED"
    assert "база не изменена" in response.json["error"]
    assert api.state() == before and api.journal() == journal and len(inserted) == 2


def test_damaged_foreign_and_v1_archives_are_refused(api, tmp_path, monkeypatch):
    fill(api)
    backup = create(api)
    path = backup_manager.get_backup_path(backup["id"])
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        database = archive.read("schedgen.sqlite3")

    v1 = zip_bytes({"manifest.json": json.dumps({"schema": "schedgen.web_editor_backup", "schema_version": 1,
                                                 "backup_kind": "manual"}),
                    "state/base_schedule.json": "{}", "state/individual_lessons.json": "{}"})
    refused = upload(api, v1)
    assert refused.status_code == 400 and refused.json["code"] == "LEGACY_BACKUP_FORMAT"
    assert "migrate_to_sqlite.py" in refused.json["error"] and "остановите Flask" in refused.json["error"]

    assert upload(api, b"not a zip").json["code"] == "INVALID_BACKUP_ZIP"
    tampered = zip_bytes({"manifest.json": json.dumps(manifest), "schedgen.sqlite3": database + b"x"})
    assert upload(api, tampered).json["code"] == "CHECKSUM_MISMATCH"
    garbage = b"SQLite format 3\x00" + b"\x01" * 4096
    broken = dict(manifest, files=[{"path": "schedgen.sqlite3", "size": len(garbage),
                                    "sha256": backup_manager._sha256(garbage)}])
    assert upload(api, zip_bytes({"manifest.json": json.dumps(broken), "schedgen.sqlite3": garbage})).json[
        "code"] in ("DATABASE_UNREADABLE", "DATABASE_CORRUPT")

    # A group lesson on Sunday passes the table checks but not the record rules.
    bad_file = tmp_path / "bad.sqlite3"
    bad_file.write_bytes(database)
    conn = sqlite3.connect(bad_file)
    conn.execute("UPDATE lessons SET day = 'So' WHERE lesson_type = 'group'")
    conn.commit()
    conn.close()
    bad = bad_file.read_bytes()
    bad_manifest = dict(manifest, files=[{"path": "schedgen.sqlite3", "size": len(bad),
                                          "sha256": backup_manager._sha256(bad)}])
    invalid = upload(api, zip_bytes({"manifest.json": json.dumps(bad_manifest), "schedgen.sqlite3": bad}))
    assert invalid.status_code == 400 and invalid.json["code"] == "INVALID_BACKUP_DATA"

    # An archive of another project root is uploaded with a warning and restored only on request.
    foreign = dict(manifest, project_root_id="0" * 16)
    uploaded = upload(api, zip_bytes({"manifest.json": json.dumps(foreign), "schedgen.sqlite3": database}))
    assert uploaded.status_code == 200 and uploaded.json["warnings"] == ["PROJECT_ROOT_MISMATCH"]
    foreign_id = uploaded.json["backup"]["id"]
    mismatch = api.admin.post(f"/api/backups/{foreign_id}/restore", json={"confirm": True})
    assert mismatch.status_code == 409 and mismatch.json["code"] == "PROJECT_ROOT_MISMATCH"
    assert api.state()["epoch"] == 1
    assert api.admin.post(f"/api/backups/{foreign_id}/restore",
                          json={"confirm": True, "allow_foreign_project": True}).status_code == 200

    # A v1 archive already in the folder is listed with the explanation, never restorable.
    legacy_id = "schedgen_backup_20260101_000000_0000abcd"
    with open(backup_manager.get_backup_path(legacy_id), "wb") as handle:
        handle.write(v1)
    listed = {item["id"]: item for item in api.admin.get("/api/backups").json["backups"]}
    assert listed[legacy_id]["valid"] is False and "migrate_to_sqlite.py" in listed[legacy_id]["invalid_reason"]
    assert listed[legacy_id]["format_version"] == 1
    restore = api.admin.post(f"/api/backups/{legacy_id}/restore", json={"confirm": True})
    assert restore.status_code == 400 and restore.json["code"] == "LEGACY_BACKUP_FORMAT"


def test_backup_routes_are_for_the_admin_only(api):
    backup = create(api)
    for login, role in (("editor_one", "editor"), ("organizer_one", "organizer"), ("viewer_one", "viewer")):
        client = api.client(login, role)
        assert client.get("/api/backups").status_code == 403
        assert client.post(f"/api/backups/{backup['id']}/restore", json={"confirm": True}).status_code == 403
    assert api.admin.post(f"/api/backups/{backup['id']}/restore", json={}).json["code"] == "CONFIRM_REQUIRED"
    assert api.admin.get("/api/restore/status").status_code == 404
    assert api.admin.post("/api/backups/bad-id/restore", json={"confirm": True}).json["code"] == "INVALID_BACKUP_ID"


def daily(today):
    return backup_manager.ensure_daily_backup(today)


def kinds():
    return sorted(item["backup_kind"] for item in backup_manager.list_backups())


def test_daily_copy_on_the_first_poll_or_change_of_a_day(api, monkeypatch):
    record = fill(api)["lessons"][0]
    editor = api.client("editor_one", "editor")
    assert editor.get("/api/changes?since=0&epoch=1").status_code == 200
    assert editor.get("/api/changes?since=0&epoch=1").status_code == 200
    assert kinds() == ["auto"]
    with api.conn() as conn:
        assert get_meta(conn, "last_auto_backup")["date"] == "2026-10-01"

    # Another process made today's copy already: the mark in the database is enough.
    backup_manager._daily_done.clear()
    assert daily(date(2026, 10, 1)) is None and kinds() == ["auto"]
    # The next day the first change makes it, before the change is written.
    monkeypatch.setattr(schedule_view, "local_today", lambda: date(2026, 10, 2))
    data_version = api.state()["data_version"]
    assert api.admin.patch(f"/api/lessons/{record['id']}",
                           json={"epoch": 1, "expected_version": 1, "changes": {"teacher": "B"}}).status_code == 200
    with api.conn() as conn:
        mark = get_meta(conn, "last_auto_backup")
    newest = {item["id"]: item for item in backup_manager.list_backups()}[mark["backup_id"]]
    assert kinds() == ["auto", "auto"] and mark["date"] == "2026-10-02" and newest["data_version"] == data_version


def test_concurrent_requests_make_one_daily_copy(api):
    fill(api)
    results = []
    threads = [threading.Thread(target=lambda: results.append(daily(date(2026, 10, 5)))) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    backup_manager._daily_done.clear()  # as in a second process
    results.append(daily(date(2026, 10, 5)))
    assert len([item for item in results if item]) == 1 and kinds() == ["auto"]


def test_only_the_last_30_automatic_copies_are_kept(api, monkeypatch):
    fill(api)
    moments = iter(datetime(2026, 11, 1, 8, tzinfo=timezone.utc) + timedelta(hours=n) for n in range(100))
    monkeypatch.setattr(backup_manager, "_utc_now", lambda: next(moments))
    manual = create(api)
    safety = backup_manager.create_backup("admin_one", "Admin", "", "safety")
    autos = [daily(date(2026, 11, 1) + timedelta(days=offset))["id"] for offset in range(32)]
    uploaded = upload(api, open(backup_manager.get_backup_path(autos[-1]), "rb").read()).json["backup"]
    remaining = {item["id"] for item in backup_manager.list_backups()}
    assert remaining == {manual["id"], safety["id"], uploaded["id"], *autos[2:]}
    assert backup_manager.prune_auto_backups() == []
