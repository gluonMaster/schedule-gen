"""Phase 02 API on the database: data rules, trial cleanup, conflicts, catalogs, room report."""
from datetime import date

import pytest

from conftest import NEXT_DATE, lesson
from gear_xls import lesson_rules, rooms_routes
from gear_xls.services.color_service import ColorService
from gear_xls.storage.db import get_meta, set_meta, write_transaction


def create(client, record):
    return client.post("/api/lessons", json={"epoch": 1, "lesson": record})


def patch(client, record, **changes):
    return client.patch(f"/api/lessons/{record['id']}", json={
        "epoch": 1, "expected_version": record["version"], "changes": changes})


def feed(client, since):
    response = client.get(f"/api/changes?since={since}&epoch=1")
    assert response.status_code == 200, response.json
    return response.json


@pytest.mark.parametrize("updates,error", [
    ({}, None),
    ({"rental_dates": ["2026-10-12", "2026-10-05", "2026-10-05"]}, None),
    ({"day": "So", "rental_dates": ["2026-10-04"]}, None),
    ({"subject": "", "teacher": "Kontakt"}, None),
    ({"day": "So", "rental_dates": []}, "Аренда в воскресенье возможна только с датами."),
    ({"rental_dates": ["2026-10-04"]}, "Поле «даты аренды»: дата 2026-10-04 не приходится на день Mo."),
    ({"rental_dates": "2026-10-05"}, "Поле «даты аренды» должно быть списком дат."),
    ({"end_time": "09:00"}, "Конец занятия должен быть позже начала."),
    ({"start_time": "9:00"}, "Поле «начало»: время должно быть в формате ЧЧ:ММ."),
])
def test_rental_rules(schedule_api, updates, error):
    response = create(schedule_api.client("organizer_one", "organizer"), lesson("rental", **updates))
    if error:
        assert response.status_code == 400 and response.json["code"] == "VALIDATION_ERROR"
        assert response.json["error"] == error and response.json["detail"]
        assert schedule_api.state()["lessons"] == []
        return
    assert response.status_code == 200, response.json
    stored = response.json["lesson"]
    assert stored["lesson_type"] == "rental" and stored["subject"] == (updates.get("subject") or "Vermietung")
    assert stored["rental_dates"] == sorted(set(updates.get("rental_dates", [])))
    assert "trial_dates" not in stored


@pytest.mark.parametrize("updates,error", [
    ({}, None),
    ({"day": "So", "trial_dates": ["2026-10-04"]}, None),
    ({"trial_dates": ["2026-10-12", "2026-10-05", "2026-10-05"]}, None),
    ({"trial_dates": ["2026-10-06"]}, "Поле «даты пробного занятия»: дата 2026-10-06 не приходится на день Mo."),
    ({"trial_dates": ["2026-09-28"]}, "Все даты пробного занятия уже прошли."),
    ({"trial_dates": []}, "У пробного занятия должна быть хотя бы одна дата."),
])
def test_trial_rules(schedule_api, updates, error):
    response = create(schedule_api.client("editor_one", "editor"), lesson("trial", **updates))
    if error:
        assert response.status_code == 400 and response.json["error"] == error
        assert schedule_api.state()["lessons"] == []
        return
    assert response.status_code == 200, response.json
    assert response.json["lesson"]["trial_dates"] == sorted(set(updates.get("trial_dates", [NEXT_DATE["Mo"]])))


@pytest.mark.parametrize("kind,role", [("group", "admin"), ("individual", "editor"), ("nachhilfe", "admin")])
def test_sunday_only_for_trial_and_dated_rental(schedule_api, kind, role):
    response = create(schedule_api.client("user", role), lesson(kind, day="So"))
    assert response.status_code == 400
    assert response.json["error"] == "В воскресенье возможны только пробные занятия и аренда."


def test_rental_keeps_id_type_and_metadata_through_changes(schedule_api):
    organizer_one = schedule_api.client("organizer_one", "organizer")
    record = create(organizer_one, lesson("rental", students="Organisation & Kontakt",
                                   metadata={"notes": "Keep this metadata"}, id="client-id")).json["lesson"]
    assert record["id"] != "client-id" and record["version"] == 1
    for dates, room, start in [(["2026-10-05"], "1.01", "10:00"), ([], "1.02", "11:00"), ([], "V1.02", "11:30")]:
        response = patch(organizer_one, record, rental_dates=dates, room=room, start_time=start, end_time="12:30")
        assert response.status_code == 200, response.json
        updated = response.json["lesson"]
        assert (updated["id"], updated["lesson_type"], updated["version"]) == (
            record["id"], "rental", record["version"] + 1)
        assert updated["rental_dates"] == dates and updated["room"] == room.removeprefix("V")
        assert (updated["teacher"], updated["students"]) == ("", "Organisation & Kontakt")
        assert updated["metadata"] == {"notes": "Keep this metadata"}
        record = updated
    assert patch(organizer_one, record, lesson_type="group").status_code == 400
    response = organizer_one.delete(f"/api/lessons/{record['id']}", json={"epoch": 1, "expected_version": record["version"]})
    assert response.status_code == 200 and schedule_api.state()["lessons"] == []


def test_new_group_without_color_gets_the_color_of_its_group(schedule_api):
    response = create(schedule_api.client("admin_one", "admin"), lesson("group", color="", students="2A Kunst"))
    assert response.status_code == 200
    assert response.json["lesson"]["color"] == lesson_rules.normalize_color(ColorService.get_color_for_group("2A Kunst"))
    response = create(schedule_api.client("admin_one", "admin"), lesson("group", room="1.02", color="rgb(255, 0, 16)"))
    assert response.json["lesson"]["color"] == "#ff0010"


def test_convert_trial_to_regular_lesson(schedule_api):
    api = schedule_api
    individual_trial = api.seed(lesson("trial", subject="Ind. Mathe Probe"))
    nachhilfe_trial = api.seed(lesson("trial", subject="Nachhilfe Deutsch", room="1.02"))
    sunday_trial = api.seed(lesson("trial", day="So"))
    regular = api.seed(lesson("individual", room="1.03"))

    def convert(login, role, record):
        return api.client(login, role).post(f"/api/lessons/{record['id']}/convert",
                                            json={"epoch": 1, "expected_version": record["version"]})

    converted = convert("editor_one", "editor", individual_trial).json["lesson"]
    assert (converted["id"], converted["lesson_type"], converted["version"]) == (individual_trial["id"], "individual", 2)
    assert "trial_dates" not in converted
    assert convert("admin_one", "admin", nachhilfe_trial).json["lesson"]["lesson_type"] == "nachhilfe"
    sunday = convert("editor_one", "editor", sunday_trial)
    assert sunday.status_code == 400 and sunday.json["error"].startswith("В воскресенье")
    not_trial = convert("admin_one", "admin", regular)
    assert not_trial.status_code == 400 and not_trial.json["code"] == "NOT_TRIAL"
    assert convert("organizer_one", "organizer", sunday_trial).status_code == 403
    assert convert("admin_one", "admin", individual_trial).json["code"] == "VERSION_CONFLICT"  # stale version 1


def test_expired_trial_is_removed_by_the_feed_only(schedule_api):
    api = schedule_api
    expired = api.seed(lesson("trial", trial_dates=["2026-09-28"]), today=date(2026, 9, 1))
    kept = api.seed(lesson("trial", room="1.02"))
    since = api.state()["data_version"]
    admin_one = api.client("admin_one", "admin")
    # Reading the schedule and the room report changes nothing.
    assert {record["id"] for record in admin_one.get("/api/schedule").json["lessons"]} == {expired["id"], kept["id"]}
    slots = admin_one.get("/api/rooms/availability").json["buildings"]["Villa"]["days"]["Mo"]
    assert list(slots) == ["1.02"]
    assert len(api.journal()) == 2

    changes = feed(admin_one, since)
    assert changes["deleted_ids"] == [expired["id"]]
    assert [record["id"] for record in api.state()["lessons"]] == [kept["id"]]
    last = api.journal()[-1]
    assert (last["author"], last["action"], last["entity_id"], last["lesson_type"]) == (
        "system", "delete", expired["id"], "trial")

    # Not more often than every few minutes, but once that has passed, again.
    again = api.seed(lesson("trial", trial_dates=["2026-09-28"], room="1.03"), today=date(2026, 9, 1))
    assert feed(admin_one, changes["data_version"])["deleted_ids"] == []
    with api.conn() as conn, write_transaction(conn):
        set_meta(conn, "last_trial_cleanup_at", "2026-01-01T00:00:00+00:00")
    assert feed(admin_one, changes["data_version"])["deleted_ids"] == [again["id"]]
    with api.conn() as conn:
        assert get_meta(conn, "last_trial_cleanup_at") > "2026-01-01T00:00:00+00:00"


def test_save_with_conflict_is_stored_and_reported_to_everybody(schedule_api):
    api = schedule_api
    group = api.seed(lesson("group", teacher="Müller"))
    since = api.state()["data_version"]
    response = create(api.client("editor_one", "editor"),
                      lesson("individual", start_time="10:30", end_time="11:30", teacher="Schmidt"))
    assert response.status_code == 200
    created = response.json["lesson"]
    expected = {"kind": "room", "day": "Mo", "start": "10:30", "end": "11:00"}
    [own] = response.json["conflicts_for_lesson"]
    assert set(own.pop("ids")) == {created["id"], group["id"]} and own == expected
    for conflicts in (api.client("admin_one", "admin").get("/api/schedule").json["conflicts"],
                      feed(api.client("organizer_one", "organizer"), since)["conflicts"]):
        [shared] = conflicts
        assert set(shared.pop("ids")) == {created["id"], group["id"]} and shared == expected
    moved = patch(api.client("editor_one", "editor"), created, room="1.02")
    assert moved.status_code == 200 and moved.json["conflicts_for_lesson"] == []
    assert api.client("admin_one", "admin").get("/api/schedule").json["conflicts"] == []


def test_catalog_add_keeps_the_former_contract(schedule_api):
    editor = schedule_api.client("editor_one", "editor")
    since = schedule_api.state()["data_version"]

    def add(key, value, client=editor):
        response = client.post("/api/spiski/add", json={"key": key, "value": value})
        return response.status_code, response.json

    assert add("teachers", "Müller Jörg") == (200, {"ok": True, "added": True})
    assert add("teachers", " MÜLLER JÖRG ") == (200, {"ok": True, "added": False, "reason": "already_exists"})
    assert add("groups", "10A") == (200, {"ok": True, "added": True})
    assert add("groups", "2A") == (200, {"ok": True, "added": True})
    assert add("unknown", "x") == (400, {"error": "Unknown spiski key: unknown"})
    assert add("teachers", "") == (400, {"error": "key and value are required"})
    assert add("teachers", "x" * 201) == (400, {"error": "value too long"})
    assert add("teachers", "a\nb") == (400, {"error": "value must be a single line"})
    assert add("teachers", "Viewer", schedule_api.client("guest", "viewer"))[0] == 403
    catalog = editor.get("/api/schedule").json["catalog"]
    assert catalog["teachers"] == ["Müller Jörg"] and catalog["groups"] == ["2A", "10A"]
    assert feed(editor, since)["catalog"] == catalog


def test_room_report_reads_the_database(schedule_api):
    api = schedule_api
    with api.conn() as conn:
        for room in ("1.10", "1.2", "K.07"):
            assert api.repository.add_catalog_item(conn, "rooms_Villa", room, author="seed").ok
    api.seed(lesson("group", room="1.10", teacher="Müller"))
    api.seed(lesson("rental", rental_dates=["2026-09-28", "2026-10-05"], teacher="Renter", students="Organisation"))
    api.seed(lesson("trial", day="So", start_time="09:05", end_time="09:50"))
    api.seed(lesson("trial", day="Di", trial_dates=["2026-09-29"]), today=date(2026, 9, 1))  # expired
    api.seed(lesson("rental", building="Kolibri", day="Sa", room="0.01", start_time="19:00", end_time="21:00"))
    before = api.journal()
    data = api.client("guest", "viewer").get("/api/rooms/availability").json
    assert data["building_order"] == ["Villa", "Kolibri"]
    assert (data["grid_start"], data["grid_end"]) == ("09:00", "21:00")
    villa = data["buildings"]["Villa"]
    assert villa["rooms"] == ["1.01", "1.2", "1.10", "K.07"]
    assert list(villa["days"]) == ["Mo", "So"]
    assert villa["days"]["Mo"]["1.01"] == [{
        "start": "10:00", "end": "11:00", "subject": "Vermietung", "students": "Organisation", "teacher": "Renter",
        "lesson_type": "rental", "rental_dates": ["2026-09-28", "2026-10-05"], "trial_dates": []}]
    assert villa["days"]["Mo"]["1.10"][0]["teacher"] == "Müller"
    assert villa["days"]["So"]["1.01"][0]["trial_dates"] == ["2026-10-04"]
    assert data["buildings"]["Kolibri"]["days"]["Sa"]["0.01"][0]["end"] == "21:00"
    assert api.journal() == before
    assert "rooms_report.js?v=20261001_rental2" in rooms_routes.ROOMS_PAGE_TEMPLATE
