"""Phase 02 API on the database: role matrix, parallel editing, columns, removed routes."""
import os

import pytest

from conftest import NEXT_DATE, lesson
from gear_xls import lesson_rules
from gear_xls.storage.db import set_meta, write_transaction

ROLES = ["admin", "editor", "organizer", "viewer", "unknown"]
TYPES = ["group", "individual", "nachhilfe", "trial", "rental"]
EDITING_ROLES = {"admin", "editor", "organizer"}


def patch(client, record, version=None, **changes):
    return client.patch(f"/api/lessons/{record['id']}", json={
        "epoch": 1, "expected_version": record["version"] if version is None else version, "changes": changes})


def delete(client, record, version=None):
    return client.delete(f"/api/lessons/{record['id']}", json={
        "epoch": 1, "expected_version": record["version"] if version is None else version})


def feed(client, since, epoch=1, editing=False):
    response = client.get(f"/api/changes?since={since}&epoch={epoch}" + ("&editing=1" if editing else ""))
    assert response.status_code == 200, response.json
    return response.json


@pytest.mark.parametrize("role", ROLES)
def test_role_matrix(schedule_api, role):
    api = schedule_api
    allowed = lesson_rules.allowed_types(role)
    client = api.client("user", role)
    actual, expected = {}, {}
    for index, kind in enumerate(TYPES):
        room = f"2.0{index}"
        stored = api.seed(lesson(kind, room=room, start_time="12:00", end_time="13:00"))
        created = client.post("/api/lessons", json={"epoch": 1, "lesson": lesson(kind, room=room)})
        changed = patch(client, stored, start_time="12:15")
        removed = delete(client, stored, version=2 if kind in allowed else 1)
        actual[kind] = (created.status_code, changed.status_code, removed.status_code)
        expected[kind] = (200, 200, 200) if kind in allowed else (403, 403, 403)
    trial = api.seed(lesson("trial", room="3.01"))
    actual["convert"] = client.post(f"/api/lessons/{trial['id']}/convert",
                                    json={"epoch": 1, "expected_version": 1}).status_code
    expected["convert"] = 200 if role in ("admin", "editor") else 403
    actual["add_column"] = client.post("/api/columns", json={
        "epoch": 1, "building": "Villa", "day": "Di", "room": "4.01"}).status_code
    expected["add_column"] = 200 if role in EDITING_ROLES else 403
    actual["unknown_type"] = client.post("/api/lessons", json={
        "epoch": 1, "lesson": lesson("individual", lesson_type="lesson")}).status_code
    expected["unknown_type"] = 400 if role in EDITING_ROLES else 403
    assert actual == expected
    # A refused request leaves no trace in the journal.
    assert {row["lesson_type"] for row in api.journal() if row["author"] == "user" and row["lesson_type"]} <= allowed


def test_type_of_rental_and_group_never_changes(schedule_api):
    api = schedule_api
    rental = api.seed(lesson("rental"))
    group = api.seed(lesson("group", room="1.02"))
    individual = api.seed(lesson("individual", room="1.03"))
    attempts = [
        ("admin", rental, {"lesson_type": "individual"}),
        ("admin", rental, {"lesson_type": "trial", "trial_dates": [NEXT_DATE["Mo"]]}),
        ("organizer", rental, {"lesson_type": "individual"}),
        ("admin", group, {"lesson_type": "individual"}),
        ("admin", individual, {"lesson_type": "group"}),
        ("editor", individual, {"lesson_type": "rental", "rental_dates": []}),
        ("organizer", individual, {"lesson_type": "rental", "rental_dates": []}),
    ]
    before = api.state()
    for role, record, changes in attempts:
        response = patch(api.client("user", role), record, **changes)
        assert response.status_code in (400, 403), (role, changes, response.json)
        assert response.json["ok"] is False and response.json["error"]
    assert api.state() == before


def test_different_lessons_changed_in_parallel_are_both_kept_and_seen(schedule_api):
    api = schedule_api
    individual = api.seed(lesson("individual"))
    rental = api.seed(lesson("rental", room="1.02"))
    since = api.state()["data_version"]
    editor_one, organizer_one = api.client("editor_one", "editor"), api.client("organizer_one", "organizer")
    assert patch(editor_one, individual, room="1.05").status_code == 200
    assert patch(organizer_one, rental, start_time="12:00", end_time="13:00").status_code == 200
    for client in (editor_one, organizer_one):
        changes = feed(client, since, editing=True)
        seen = {record["id"]: record for record in changes["lessons"]}
        assert seen[individual["id"]]["room"] == "1.05" and seen[rental["id"]]["start_time"] == "12:00"
        assert changes["reload_required"] is False and changes["deleted_ids"] == []
        assert changes["conflicts"] == [] and changes["columns"] is not None
    assert [(user["login"], user["editing"]) for user in changes["presence"]] == [
        ("editor_one", True), ("organizer_one", True)]
    assert feed(organizer_one, changes["data_version"])["lessons"] == []


def test_second_writer_of_one_lesson_gets_current_record_and_author(schedule_api):
    api = schedule_api
    rental = api.seed(lesson("rental"))
    admin_one, organizer_one = api.client("admin_one", "admin"), api.client("organizer_one", "organizer")
    first = patch(organizer_one, rental, room="0.08")
    assert first.status_code == 200 and first.json["lesson"]["version"] == 2
    stale = patch(admin_one, rental, start_time="12:00", end_time="13:00")  # admin_one still has version 1
    assert stale.status_code == 409 and stale.json["code"] == "VERSION_CONFLICT"
    assert stale.json["current"] == first.json["lesson"]
    assert stale.json["changed_by"] == "organizer_one" and stale.json["changed_at"]
    assert stale.json["error"].startswith("Запись уже изменил")
    [stored] = api.state()["lessons"]
    assert (stored["room"], stored["start_time"], stored["version"]) == ("0.08", "10:00", 2)
    # Only an explicit second attempt on the shown state changes it.
    retry = patch(admin_one, stale.json["current"], start_time="12:00", end_time="13:00")
    assert retry.status_code == 200
    assert {key: retry.json["lesson"][key] for key in ("id", "lesson_type", "room", "start_time", "version")} == {
        "id": rental["id"], "lesson_type": "rental", "room": "0.08", "start_time": "12:00", "version": 3}


def test_change_of_a_lesson_deleted_meanwhile_names_who_deleted_it(schedule_api):
    api = schedule_api
    individual = api.seed(lesson("individual"))
    assert delete(api.client("editor_one", "editor"), individual).status_code == 200
    for response in (patch(api.client("admin_one", "admin"), individual, room="1.02"),
                     delete(api.client("admin_one", "admin"), individual)):
        assert response.status_code == 404 and response.json["code"] == "NOT_FOUND"
        assert response.json["changed_by"] == "editor_one" and response.json["changed_at"]


def test_stale_epoch_is_refused_and_feed_requires_reload(schedule_api):
    api = schedule_api
    individual = api.seed(lesson("individual"))
    with api.conn() as conn, write_transaction(conn):
        set_meta(conn, "epoch", 2)  # what a restore or an optimizer result load will do
    admin_one = api.client("admin_one", "admin")
    before = api.state()
    for response in (
        admin_one.post("/api/lessons", json={"epoch": 1, "lesson": lesson("group", room="1.02")}),
        patch(admin_one, individual, room="1.03"),
        delete(admin_one, individual),
        admin_one.post("/api/columns", json={"epoch": 1, "building": "Villa", "day": "Mo", "room": "1.09"}),
    ):
        assert response.status_code == 409 and response.json["code"] == "EPOCH_CHANGED"
    assert api.state() == before
    assert feed(admin_one, 0)["reload_required"] is True
    assert feed(admin_one, 0, epoch=2)["reload_required"] is False
    assert feed(admin_one, 99, epoch=2)["reload_required"] is True  # newer than the database


def test_unchanged_save_keeps_version_and_data_version(schedule_api):
    api = schedule_api
    group = api.seed(lesson("group"))
    before = api.state()["data_version"]
    response = patch(api.client("admin_one", "admin"), group, room="1.01", subject="Mathe")
    assert response.status_code == 200 and response.json["lesson"]["version"] == 1
    assert api.state()["data_version"] == before


def column_request(client, lessons, room="2.05", day="Di"):
    return client.delete("/api/columns", json={
        "epoch": 1, "building": "Villa", "day": day, "room": room,
        "expected_lessons": [{"id": record["id"], "version": record["version"]} for record in lessons]})


def test_column_is_deleted_only_with_the_lessons_seen_in_it(schedule_api):
    api = schedule_api
    admin_one = api.client("admin_one", "admin")
    added = admin_one.post("/api/columns", json={"epoch": 1, "building": "Villa", "day": "Di", "room": "V2.05"})
    assert added.status_code == 200 and added.json["added"] is True
    assert added.json["column"] == {"building": "Villa", "day": "Di", "room": "2.05"}
    assert admin_one.post("/api/columns", json={"epoch": 1, "building": "Villa", "day": "Di", "room": "2.05"}).json[
        "added"] is False
    schedule = admin_one.get("/api/schedule").json
    assert {"building": "Villa", "day": "Di", "room": "2.05"} in schedule["columns"]  # empty, but kept
    since = schedule["data_version"]
    seen = [api.seed(lesson("individual", day="Di", room="2.05"))]
    later = api.seed(lesson("trial", day="Di", room="2.05", start_time="12:00", end_time="12:30"))
    stale = column_request(admin_one, seen)
    assert stale.status_code == 409 and stale.json["code"] == "COLUMN_CHANGED"
    assert {record["id"] for record in stale.json["current"]} == {seen[0]["id"], later["id"]}
    assert len(api.state()["lessons"]) == 2 and api.state()["columns"]
    removed = column_request(admin_one, stale.json["current"])
    assert removed.status_code == 200 and set(removed.json["deleted_ids"]) == {seen[0]["id"], later["id"]}
    state = api.state()
    assert state["lessons"] == [] and state["columns"] == []
    changes = feed(api.client("editor_one", "editor"), since)
    assert set(changes["deleted_ids"]) == {seen[0]["id"], later["id"]}
    assert {"building": "Villa", "day": "Di", "room": "2.05"} not in changes["columns"]
    # Other pages learn which column went and who deleted it.
    [deleted] = changes["deleted_columns"]
    assert {key: deleted[key] for key in ("building", "day", "room", "changed_by")} == {
        "building": "Villa", "day": "Di", "room": "2.05", "changed_by": "admin_one"}
    assert deleted["changed_at"]
    assert feed(admin_one, changes["data_version"])["deleted_columns"] == []


@pytest.mark.parametrize("role,kinds,status", [
    ("editor", ["individual", "trial"], 200),
    ("editor", ["individual", "rental"], 403),
    ("editor", ["group"], 403),
    ("organizer", [], 200),
    ("organizer", ["rental", "rental"], 200),
    ("organizer", ["rental", "nachhilfe"], 403),
    ("admin", ["group", "rental", "nachhilfe"], 200),
    ("viewer", [], 403),
])
def test_column_deletion_follows_role_types(schedule_api, role, kinds, status):
    api = schedule_api
    with api.conn() as conn:
        assert api.repository.add_column(conn, "Villa", "Di", "2.05", author="seed", epoch=1).ok
    records = [api.seed(lesson(kind, day="Di", room="2.05", start_time=f"1{index}:00", end_time=f"1{index}:30"))
               for index, kind in enumerate(kinds)]
    before = api.state()
    response = column_request(api.client("user", role), records)
    assert response.status_code == status, response.json
    if status == 403:
        assert api.state() == before
    if status == 403 and role != "viewer":
        assert response.json["code"] == "FORBIDDEN" and len(response.json["current"]) == len(kinds)
    if status == 200:
        assert api.state()["lessons"] == [] and api.state()["columns"] == []


def test_schedule_payload_and_columns_of_empty_days(schedule_api):
    api = schedule_api
    api.seed(lesson("group", room="1.10"))
    api.seed(lesson("group", room="K.07", start_time="12:00", end_time="13:00"))
    api.seed(lesson("rental", building="Kolibri", day="Sa", room="0.01", end_time="21:00"))
    data = api.client("viewer", "viewer").get("/api/schedule").json
    assert set(data) == {"ok", "epoch", "data_version", "lessons", "columns", "conflicts", "catalog",
                         "server_date", "last_publication"}
    assert (data["epoch"], data["server_date"], data["last_publication"]) == (1, "2026-10-01", None)
    columns = [(item["building"], item["day"], item["room"]) for item in data["columns"]]
    assert columns[:3] == [("Villa", "Mo", "K.07"), ("Villa", "Mo", "1.10"), ("Villa", "Di", "K.07")]
    assert ("Kolibri", "Sa", "0.01") in columns and ("Kolibri", "So", "0.01") in columns
    assert len(columns) == 8 + 7  # Villa: two rooms on Mo, the first room on 6 other days


def test_removed_and_temporarily_unavailable_routes(schedule_api):
    admin_one = schedule_api.client("admin_one", "admin")
    for method, url in [("post", "/api/lock/acquire"), ("get", "/api/lock/status"), ("delete", "/api/lock"),
                        ("get", "/api/status"), ("post", "/api/schedule/publish"), ("post", "/api/blocks"),
                        ("put", "/api/blocks/some-id"), ("get", "/api/individual_lessons")]:
        assert getattr(admin_one, method)(url, json={}).status_code == 404, url
    for method, url in [("get", "/api/backups"), ("post", "/api/backups/upload"),
                        ("post", "/api/backups/some-id/restore"), ("get", "/api/restore/status"),
                        ("post", "/export_to_excel")]:
        response = getattr(admin_one, method)(url, json={})
        assert response.status_code == 503 and "временно недоступ" in response.json["error"], url
    anonymous = schedule_api.app.test_client()
    response = anonymous.get("/api/changes?since=0&epoch=1")
    assert response.status_code == 401 and response.json["code"] == "UNAUTHORIZED"


def test_missing_database_is_reported_not_created(schedule_api):
    os.remove(schedule_api.db_path)
    response = schedule_api.client("admin_one", "admin").get("/api/schedule")
    assert response.status_code == 503 and response.json["code"] == "DATABASE_UNAVAILABLE"
    assert not os.path.exists(schedule_api.db_path)


def test_health_reports_only_the_number_of_active_users(schedule_api):
    api = schedule_api
    for login, role in (("admin_one", "admin"), ("organizer_one", "organizer"), ("admin_one", "admin")):
        feed(api.client(login, role), 0)
    health = api.app.test_client().get("/health").json
    assert health["active_users"] == 2 and "organizer_one" not in str(health).casefold()
