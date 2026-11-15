"""Project bookings through the API: rights by layer, ROOM_OCCUPIED, hidden pupil names, pages
(phase 01 of project-bookings)."""
import json
import logging
import os
import re
import secrets
import shutil
from datetime import date

import bcrypt
import pytest

from conftest import NEXT_DATE, ROOT, lesson
from gear_xls import projects, runtime_paths

LEAD = ("lead_one", "project_lead", ["frauentreff"])
PUPIL = "Max Muster"


def post(client, record):
    return client.post("/api/lessons", json={"epoch": 1, "lesson": record})


def patch(client, record, version=None, **changes):
    return client.patch(f"/api/lessons/{record['id']}", json={
        "epoch": 1, "expected_version": record["version"] if version is None else version, "changes": changes})


def delete(client, record, version=None):
    return client.delete(f"/api/lessons/{record['id']}", json={
        "epoch": 1, "expected_version": record["version"] if version is None else version})


def booking(**updates):
    return lesson("project", **updates)


# --- Rights by layer --------------------------------------------------------------------------

# who, projects of the session, expected: own booking create / change / delete, foreign booking
# create / change, move of an own booking to another project, change of an individual lesson,
# add a column.
CASES = [
    ("admin", [], (200, 200, 200, 200, 200, 200, 200, 200)),
    ("editor", [], (200, 200, 200, 200, 200, 200, 200, 200)),
    ("manager", [], (200, 200, 200, 200, 200, 200, 403, 200)),
    ("project_lead", ["frauentreff"], (200, 200, 200, 403, 403, 403, 403, 200)),
    ("project_lead", [], (403, 403, 403, 403, 403, 403, 403, 403)),
    ("organizer", [], (403, 403, 403, 403, 403, 403, 403, 200)),
    ("viewer", [], (403, 403, 403, 403, 403, 403, 403, 403)),
]


@pytest.mark.parametrize("role,scope,expected", CASES)
def test_bookings_follow_the_projects_of_the_user(schedule_api, role, scope, expected):
    api = schedule_api
    client = api.client("user", role, scope)
    own = api.seed(booking(room="1.01"))
    foreign = api.seed(booking(room="1.02", project="mit-respekt", subject="Workshop"))
    mover = api.seed(booking(room="1.03"))
    individual = api.seed(lesson("individual", room="1.04"))
    created = post(client, booking(room="2.01"))
    changed = patch(client, own, comment="Anmeldung bei der Leitung")
    removed = delete(client, own, version=2 if changed.status_code == 200 else 1)
    foreign_created = post(client, booking(room="2.02", project="mit-respekt"))
    foreign_changed = patch(client, foreign, start_time="10:15")
    moved = patch(client, mover, project="mit-respekt")
    individual_changed = patch(client, individual, room="1.09")
    added = client.post("/api/columns", json={"epoch": 1, "building": "Villa", "day": "Di", "room": "4.01"})
    responses = (created, changed, removed, foreign_created, foreign_changed, moved, individual_changed, added)
    assert tuple(response.status_code for response in responses) == expected, [r.json for r in responses]
    if created.status_code == 200:
        assert created.json["lesson"]["project"] == "frauentreff" and created.json["lesson"]["color"] is None
    if changed.status_code == 200:
        assert changed.json["lesson"]["comment"] == "Anmeldung bei der Leitung"
    # A refused request leaves no trace in the journal.
    refused = {lesson_id for response, lesson_id in ((foreign_changed, foreign["id"]), (moved, mover["id"]))
               if response.status_code == 403}
    assert not refused & {row["entity_id"] for row in api.journal() if row["author"] == "user"}


def test_column_with_foreign_bookings_is_not_deleted_by_a_lead(schedule_api):
    api = schedule_api
    with api.conn() as conn:
        assert api.repository.add_column(conn, "Villa", "Di", "2.05", author="seed", epoch=1).ok
    own = api.seed(booking(day="Di", room="2.05", start_time="10:00", end_time="10:30"))
    foreign = api.seed(booking(day="Di", room="2.05", start_time="11:00", end_time="11:30", project="mit-respekt"))
    lead = api.client(*LEAD)

    def remove(lessons):
        return lead.delete("/api/columns", json={
            "epoch": 1, "building": "Villa", "day": "Di", "room": "2.05",
            "expected_lessons": [{"id": record["id"], "version": record["version"]} for record in lessons]})

    refused = remove([own, foreign])
    assert refused.status_code == 403 and refused.json["code"] == "FORBIDDEN"
    assert delete(lead, foreign).status_code == 403
    assert delete(api.client("manager_one", "manager"), foreign).status_code == 200
    assert remove([own]).status_code == 200 and api.state()["lessons"] == []


def test_unknown_project_and_type_change_are_refused(schedule_api):
    api = schedule_api
    admin = api.client("admin_one", "admin")
    unknown = post(admin, booking(project="unbekannt"))
    assert unknown.status_code == 400 and unknown.json["code"] == "UNKNOWN_PROJECT"
    stored = api.seed(booking())
    assert patch(admin, stored, project="unbekannt").json["code"] == "UNKNOWN_PROJECT"
    to_lesson = patch(admin, stored, lesson_type="individual")
    assert to_lesson.status_code == 400 and to_lesson.json["error"] == "Тип брони проекта менять нельзя."
    # A booking of a project removed from projects.json stays readable and editable by the admin.
    orphan = api.seed(booking(project="alt-projekt", room="1.05"))
    assert orphan["id"] in {record["id"] for record in admin.get("/api/schedule").json["lessons"]}
    assert patch(admin, orphan, subject="Altes Treffen").status_code == 200
    assert patch(api.client(*LEAD), orphan, version=2, subject="x").status_code == 403


def test_booking_rules_reach_the_user_in_russian(schedule_api):
    lead = schedule_api.client(*LEAD)
    cases = [
        (booking(rental_dates=["2026-09-28"]), "Все даты брони уже прошли."),
        (booking(comment="x" * 1001), "Комментарий длиннее 1000 символов."),
        (booking(day="So"), "Бронь в воскресенье возможна только с датами."),
        (booking(project=""), "Не заполнено поле «проект»."),
        (booking(rental_dates=[NEXT_DATE["Di"]]), f"Поле «даты брони»: дата {NEXT_DATE['Di']} не приходится на день Mo."),
    ]
    for record, message in cases:
        response = post(lead, record)
        assert (response.status_code, response.json["error"]) == (400, message)
    individual = post(schedule_api.client("editor_one", "editor"), lesson("individual", comment="Hinweis"))
    assert individual.json["error"] == "Комментарий бывает только у брони проекта."


# --- ROOM_OCCUPIED ------------------------------------------------------------------------------

def test_lead_cannot_book_an_occupied_room_others_are_warned(schedule_api):
    api = schedule_api
    group = api.seed(lesson("group", start_time="10:00", end_time="11:00"))  # Villa Mo 1.01
    lead = api.client(*LEAD)
    before = api.journal()

    occupied = post(lead, booking(start_time="10:30", end_time="11:30"))
    assert occupied.status_code == 409 and occupied.json["code"] == "ROOM_OCCUPIED"
    assert occupied.json["error"].startswith("Аудитория в это время уже занята")
    [overlap] = occupied.json["conflicts"]
    assert overlap["kind"] == "room" and group["id"] in overlap["ids"]
    assert api.journal() == before

    adjacent = post(lead, booking(start_time="11:00", end_time="12:00"))
    assert adjacent.status_code == 200 and adjacent.json["conflicts_for_lesson"] == []
    own = adjacent.json["lesson"]
    moved = patch(lead, own, start_time="10:30")
    assert moved.status_code == 409 and moved.json["current"] == own
    assert [record for record in api.state()["lessons"] if record["id"] == own["id"]] == [own]

    # The editor puts a lesson over the booking: stored with a warning, as before.
    lesson_over = post(api.client("editor_one", "editor"), lesson("individual", start_time="11:30", end_time="12:30"))
    assert lesson_over.status_code == 200 and lesson_over.json["conflicts_for_lesson"]
    # The overlap the lead did not make blocks neither a comment nor a move that keeps it.
    commented = patch(lead, own, comment="Raum bitte lüften")
    assert commented.status_code == 200
    shifted = patch(lead, commented.json["lesson"], start_time="11:15", end_time="12:15")
    assert shifted.status_code == 200 and shifted.json["conflicts_for_lesson"]

    # Manager and admin book over a lesson with a warning.
    for login, role in (("manager_one", "manager"), ("admin_one", "admin")):
        warned = post(api.client(login, role), booking(start_time="10:00", end_time="10:30", subject=role))
        assert warned.status_code == 200 and warned.json["conflicts_for_lesson"], role


def test_dated_booking_is_refused_only_on_a_real_overlap(schedule_api):
    api = schedule_api
    api.seed(lesson("rental", room="1.05", rental_dates=[NEXT_DATE["Mo"]]))
    api.seed(lesson("individual", room="1.06"))
    lead = api.client(*LEAD)
    later = "2026-10-12"  # the Monday after NEXT_DATE["Mo"]
    assert post(lead, booking(room="1.05", rental_dates=[later])).status_code == 200
    assert post(lead, booking(room="1.05", rental_dates=[NEXT_DATE["Mo"]])).json["code"] == "ROOM_OCCUPIED"
    assert post(lead, booking(room="1.06", rental_dates=[later])).json["code"] == "ROOM_OCCUPIED"


# --- Hidden names of pupils -------------------------------------------------------------------------

def pupil_data(api):
    for kind, room in (("individual", "1.01"), ("nachhilfe", "1.02"), ("trial", "1.03")):
        api.seed(lesson(kind, room=room, students=PUPIL))
    api.seed(lesson("group", room="1.04", students="2A"))
    api.seed(lesson("rental", room="1.05", students="Verein Kontakt"))
    with api.conn() as conn:
        for value in (PUPIL, "2A"):
            assert api.repository.add_catalog_item(conn, "groups", value, author="seed").ok


def copy_page_assets():
    for folder in ("static", "js_modules"):
        target = os.path.join(runtime_paths.get_gear_xls_dir(), folder)
        if not os.path.isdir(target):
            shutil.copytree(ROOT / "gear_xls" / folder, target)


def test_lead_gets_no_names_of_pupils_anywhere(schedule_api):
    api = schedule_api
    pupil_data(api)
    copy_page_assets()
    lead = api.client(*LEAD)
    schedule = lead.get("/api/schedule").json
    shown = {record["room"]: record for record in schedule["lessons"]}
    for room in ("1.01", "1.02", "1.03"):
        assert (shown[room]["students"], shown[room]["students_hidden"]) == ("", True)
    assert shown["1.04"]["students"] == "2A" and shown["1.05"]["students"] == "Verein Kontakt"
    assert schedule["catalog"]["groups"] == []
    individual = next(record for record in api.state()["lessons"] if record["room"] == "1.01")
    answers = [
        lead.get("/api/schedule"),
        lead.get("/schedule"),
        lead.get("/api/changes?since=0&epoch=1"),
        lead.get("/api/rooms/availability"),
        patch(lead, individual, room="1.09"),  # FORBIDDEN with the current record
        post(lead, booking(room="1.01", start_time="10:30", end_time="11:30")),  # ROOM_OCCUPIED
        lead.delete("/api/columns", json={"epoch": 1, "building": "Villa", "day": "Mo", "room": "1.01",
                                          "expected_lessons": [{"id": individual["id"], "version": 1}]}),
    ]
    assert [response.status_code for response in answers] == [200, 200, 200, 200, 403, 409, 403]
    assert answers[4].json["current"]["students_hidden"] is True
    assert answers[2].json["catalog"]["groups"] == []
    for response in answers:
        assert PUPIL not in response.get_data(as_text=True), response.request.path
    # The other roles see the names, as before.
    for login, role in (("manager_one", "manager"), ("editor_one", "editor"), ("guest", "viewer")):
        client = api.client(login, role)
        assert PUPIL in client.get("/api/schedule").get_data(as_text=True), role
        assert PUPIL in client.get("/api/rooms/availability").get_data(as_text=True), role


def test_catalogs_are_filled_only_by_lesson_roles(schedule_api):
    def add(login, role, value):
        return schedule_api.client(login, role, ["frauentreff"]).post(
            "/api/spiski/add", json={"key": "subjects", "value": value}).status_code

    assert add("lead_one", "project_lead", "Frauentreff") == 403
    assert add("manager_one", "manager", "Elterncafé") == 403
    assert add("organizer_one", "organizer", "Tanz") == 200


# --- Pages, room report, projects file, login ----------------------------------------------------------

def page_globals(html):
    found = dict(re.findall(r"window\.(SCHEDGEN_PROJECTS|SCHEDGEN_ACCESS) = (.*?);\n", html))
    return json.loads(found["SCHEDGEN_PROJECTS"]), json.loads(found["SCHEDGEN_ACCESS"])


def test_pages_get_the_projects_and_the_rights_of_the_user(schedule_api):
    api = schedule_api
    copy_page_assets()
    for path in ("/schedule", "/rooms"):
        listed, rights = page_globals(api.client(*LEAD).get(path).get_data(as_text=True))
        assert [(item["key"], item["name"], item["color"], item["label"]) for item in listed][:2] == [
            ("frauentreff", "Frauentreff", "#c2185b", "Frauentreff"),
            ("sozialpaedagogik", "Sozialpädagogik", "#00897b", "Sozialpäd.")]
        assert rights == {"role": "project_lead", "types": ["project"], "projects": ["frauentreff"],
                          "can_edit": True, "hide_students": True}
        _, editor = page_globals(api.client("editor_one", "editor").get(path).get_data(as_text=True))
        assert (editor["projects"], editor["hide_students"], editor["can_edit"]) == ("*", False, True)
        assert "project" in editor["types"] and "group" not in editor["types"]
        _, viewer = page_globals(api.client("guest", "viewer").get(path).get_data(as_text=True))
        assert (viewer["types"], viewer["projects"], viewer["can_edit"]) == ([], [], False)


def test_room_report_shows_bookings_with_their_project(schedule_api):
    api = schedule_api
    api.seed(booking(rental_dates=[NEXT_DATE["Mo"]]))
    api.seed(booking(room="1.02", project="sozialpaedagogik"))
    api.seed(booking(room="1.03", project="alt-projekt"))
    api.seed(booking(room="1.04", rental_dates=["2026-09-28"]), today=date(2026, 9, 1))  # expired: not shown
    rooms = api.client("admin_one", "admin").get("/api/rooms/availability").json["buildings"]["Villa"]["days"]["Mo"]
    assert sorted(rooms) == ["1.01", "1.02", "1.03"]
    [first] = rooms["1.01"]
    assert {key: first[key] for key in ("lesson_type", "project", "project_name", "project_label", "project_color",
                                        "rental_dates")} == {
        "lesson_type": "project", "project": "frauentreff", "project_name": "Frauentreff",
        "project_label": "Frauentreff", "project_color": "#c2185b", "rental_dates": [NEXT_DATE["Mo"]]}
    assert rooms["1.02"][0]["project_label"] == "Sozialpäd."
    assert (rooms["1.03"][0]["project_name"], rooms["1.03"][0]["project_color"]) == ("alt-projekt", None)
    assert "comment" not in first


def write(path, content):
    with open(path, "w", encoding="utf-8") as target:
        target.write(content)


def test_projects_file_is_checked_and_reread(schedule_api, caplog):
    path = schedule_api.projects_path
    assert [item["key"] for item in projects.load_projects()] == ["frauentreff", "sozialpaedagogik", "mit-respekt"]
    write(path, json.dumps({"projects": [{"key": "neu", "name": "Neues Projekt", "color": "#ABCDEF"}]}))
    assert projects.load_projects() == [{"key": "neu", "name": "Neues Projekt", "color": "#abcdef",
                                         "label": "Neues Projekt"}]
    broken = [
        "{not json",
        json.dumps({"projects": [{"key": "Neu", "name": "x", "color": "#abcdef"}]}),
        json.dumps({"projects": [{"key": "a", "name": "x", "color": "#abcdef"},
                                 {"key": "a", "name": "y", "color": "#abcdef"}]}),
        json.dumps({"projects": [{"key": "a", "name": "x", "color": "blau"}]}),
        json.dumps([]),
    ]
    with caplog.at_level(logging.WARNING, logger="gear_xls.projects"):
        for content in broken:
            write(path, content)
            assert projects.load_projects() == [], content
    assert len([record for record in caplog.records if "Projects config ignored" in record.getMessage()]) == len(broken)
    os.remove(path)
    assert projects.load_projects() == []
    response = post(schedule_api.client("admin_one", "admin"), booking())
    assert response.json["code"] == "UNKNOWN_PROJECT"


def test_login_keeps_the_projects_of_the_user(schedule_api):
    copy_page_assets()
    secret = secrets.token_hex(8)  # a fresh password of this test only
    users = {"users": [{"login": "lead_one", "display_name": "Lead One", "role": "project_lead",
                        "projects": ["frauentreff", 5],
                        "password_hash": bcrypt.hashpw(secret.encode(), bcrypt.gensalt(rounds=4)).decode()}]}
    write(runtime_paths.get_users_json_path(), json.dumps(users, ensure_ascii=False))
    client = schedule_api.app.test_client()
    assert client.post("/login", data={"login": "lead_one", "password": secret}).status_code == 302
    _, rights = page_globals(client.get("/schedule").get_data(as_text=True))
    assert (rights["role"], rights["projects"], rights["hide_students"]) == ("project_lead", ["frauentreff"], True)
    assert post(client, booking()).status_code == 200
