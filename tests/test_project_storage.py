"""Project bookings in the storage: schema v3, rules, cleanup, conflicts (phase 01 of project-bookings)."""
import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from gear_xls import backup_manager, lesson_rules, schedule_conflicts  # noqa: E402
from gear_xls.storage import db, legacy_export, repository, schema  # noqa: E402
from gear_xls.storage.records import prepare_lesson  # noqa: E402

TODAY = date(2026, 11, 16)  # Monday
MONDAY, NEXT_MONDAY, LAST_MONDAY = "2026-11-16", "2026-11-23", "2026-11-09"


def booking(**updates):
    return {"lesson_type": "project", "building": "Villa", "day": "Mo", "room": "0.06", "start_time": "12:00",
            "end_time": "15:00", "subject": "Frauentreff", "teacher": "Leitung", "students": "Frauen",
            "project": "frauentreff", "rental_dates": [], "comment": "", **updates}


def lesson(kind, **updates):
    record = {"lesson_type": kind, "building": "Villa", "day": "Mo", "room": "0.06", "start_time": "10:00",
              "end_time": "11:00", "subject": "Mathe", "teacher": "Müller", "students": "2A"}
    if kind == "trial":
        record["trial_dates"] = [NEXT_MONDAY]
    if kind == "rental":
        record.update(subject="Vermietung", rental_dates=[])
    return {**record, **updates}


@pytest.fixture
def conn(tmp_path):
    path = str(tmp_path / "schedgen.sqlite3")
    db.connect(path, create=True).close()
    with db.open_db(path) as connection:
        yield connection


def create(conn, record, today=TODAY):
    result = repository.create_lesson(conn, record, author="seed", epoch=1, today=today)
    assert result.ok, result.message
    return result.value


# --- Schema v3 ------------------------------------------------------------------------

V2_ROWS = [  # (id, type, room, start, color, trial_dates, rental_dates), in this insertion order
    ("g", "group", "1.01", "10:00", "#abcdef", None, None),
    ("i", "individual", "1.02", "10:00", "#fffbd3", None, None),
    ("n", "nachhilfe", "1.03", "10:00", None, None, None),
    ("t", "trial", "1.04", "10:00", None, json.dumps([NEXT_MONDAY]), None),
    ("r", "rental", "1.05", "19:00", None, None, json.dumps([MONDAY])),
]


def v2_database(path):
    old = sqlite3.connect(path, isolation_level=None)
    old.execute("BEGIN")
    schema.migrate_step(old, 1, "2026-11-01T00:00:00+00:00")
    schema.migrate_step(old, 2, "2026-11-01T00:00:00+00:00")
    for lesson_id, kind, room, start, color, trial_dates, rental_dates in V2_ROWS:
        old.execute(
            "INSERT INTO lessons (id, lesson_type, building, day, room, start_time, end_time, subject, teacher,"
            " students, color, trial_dates, rental_dates, metadata, version)"
            " VALUES (?, ?, 'Villa', 'Mo', ?, ?, '21:00', 'Fach', 'T', 'S', ?, ?, ?, '{\"x\": 1}', 3)",
            (lesson_id, kind, room, start, color, trial_dates, rental_dates))
    old.execute("PRAGMA user_version = 2")
    old.execute("COMMIT")
    old.close()


def test_v2_database_becomes_v3_with_rows_order_and_checks(tmp_path):
    path = str(tmp_path / "v2.sqlite3")
    v2_database(path)
    with db.open_db(path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == schema.SCHEMA_VERSION == 3
        assert db.integrity_check(conn) == ["ok"]
        lessons = repository.read_state(conn)["lessons"]
        assert [record["id"] for record in lessons] == [row[0] for row in V2_ROWS]
        assert all("project" not in record and "comment" not in record for record in lessons)
        assert lessons[3]["trial_dates"] == [NEXT_MONDAY] and lessons[4]["rental_dates"] == [MONDAY]
        assert (lessons[0]["color"], lessons[0]["metadata"], lessons[0]["version"]) == ("#abcdef", {"x": 1}, 3)
        assert conn.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'lessons'"
                            " AND name = 'lessons_by_column'").fetchone()
        stored = create(conn, booking(rental_dates=[NEXT_MONDAY], comment="Treffen\nfür Frauen"))
    with db.open_db(path) as conn:  # reopening migrates nothing again
        assert repository.get_lesson(conn, stored["id"]) == stored
        bad_rows = [
            "INSERT INTO lessons (id, lesson_type, building, day, room, start_time, end_time, subject, rental_dates)"
            " VALUES ('p1', 'project', 'Villa', 'Mo', '1', '10:00', '11:00', 'X', '[]')",  # no project key
            "INSERT INTO lessons (id, lesson_type, building, day, room, start_time, end_time, subject, project)"
            " VALUES ('p2', 'project', 'Villa', 'Mo', '1', '10:00', '11:00', 'X', 'frauentreff')",  # no dates
            "INSERT INTO lessons (id, lesson_type, building, day, room, start_time, end_time, subject, comment)"
            " VALUES ('g2', 'group', 'Villa', 'Mo', '1', '10:00', '11:00', 'X', 'note')",  # comment of a lesson
            "INSERT INTO lessons (id, lesson_type, building, day, room, start_time, end_time, subject, project)"
            " VALUES ('g3', 'group', 'Villa', 'Mo', '1', '10:00', '11:00', 'X', 'frauentreff')",
        ]
        for statement in bad_rows:
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(statement)


def test_backup_of_schema_v2_restores_into_v3(tmp_path, conn):
    path = str(tmp_path / "v2-backup.sqlite3")
    v2_database(path)
    info, dataset = backup_manager._inspect_database(path, strict=True)
    assert info["db_schema_version"] == 2 and len(dataset["lessons"]) == len(V2_ROWS)
    assert repository.replace_dataset(conn, dataset, author="admin", reason="restore").ok
    restored = repository.read_state(conn)["lessons"]
    assert [record["id"] for record in restored] == [row[0] for row in V2_ROWS]


# --- Rules --------------------------------------------------------------------------------

def test_valid_booking_keeps_key_comment_and_dates_and_loses_its_color():
    record, error = prepare_lesson(booking(color="#123456", comment="  Treffen\nfür Frauen  ",
                                           rental_dates=[NEXT_MONDAY, MONDAY, MONDAY]))
    assert error is None
    assert (record["project"], record["comment"], record["color"]) == ("frauentreff", "Treffen\nfür Frauen", None)
    assert record["rental_dates"] == [MONDAY, NEXT_MONDAY]
    weekly, error = prepare_lesson({key: value for key, value in booking().items() if key != "comment"})
    assert error is None and weekly["rental_dates"] == [] and weekly["comment"] == ""


@pytest.mark.parametrize("record,error", [
    (booking(project=None), "project required"),
    (booking(project="Frauen Treff"), "project invalid"),
    (booking(comment="x" * 1001), "comment too long"),
    (booking(comment=5), "comment must be a string"),
    (booking(day="So"), lesson_rules.SUNDAY_BOOKING_ERROR),
    (booking(rental_dates=["2026-11-17"]), "booking_dates contains date 2026-11-17 not matching block day Mo"),
    (lesson("individual", comment="note"), "comment is allowed only for project bookings"),
    (lesson("individual", project="frauentreff"), "project is allowed only for project bookings"),
])
def test_booking_rules(record, error):
    assert prepare_lesson(record) == (None, error)


def test_sunday_booking_with_dates_and_rental_message_unchanged():
    sunday = "2026-11-22"
    assert prepare_lesson(booking(day="So", rental_dates=[sunday]))[1] is None
    assert prepare_lesson(lesson("rental", day="So"))[1] == "Sunday rental must contain at least one date"


def test_type_of_a_booking_never_changes_and_past_bookings_are_refused(conn):
    stored = create(conn, booking())
    individual = create(conn, lesson("individual", room="1.01"))
    attempts = [
        (stored, {"lesson_type": "individual", "project": None, "rental_dates": None, "comment": ""}),
        (individual, {"lesson_type": "project", "project": "frauentreff", "rental_dates": []}),
    ]
    for record, changes in attempts:
        result = repository.update_lesson(conn, record["id"], changes, expected_version=1, author="admin",
                                          epoch=1, today=TODAY)
        assert (result.error, result.message) == (repository.VALIDATION, lesson_rules.PROJECT_TYPE_CHANGE_ERROR)
    past = repository.create_lesson(conn, booking(rental_dates=[LAST_MONDAY]), author="u", epoch=1, today=TODAY)
    assert (past.error, past.message) == (repository.VALIDATION, lesson_rules.BOOKING_EXPIRED_ERROR)
    partly = create(conn, booking(rental_dates=[LAST_MONDAY, NEXT_MONDAY], room="0.07"))
    assert partly["rental_dates"] == [LAST_MONDAY, NEXT_MONDAY]


def test_cleanup_removes_expired_trials_and_dated_bookings_only(conn):
    past = date(2026, 11, 1)
    expired_booking = create(conn, booking(rental_dates=[LAST_MONDAY]), today=past)
    expired_trial = create(conn, lesson("trial", trial_dates=[LAST_MONDAY], room="1.01"), today=past)
    kept = [
        create(conn, booking(room="0.07")),  # weekly
        create(conn, booking(room="0.08", rental_dates=[MONDAY])),  # today counts
        create(conn, lesson("rental", room="1.02", rental_dates=[LAST_MONDAY]), today=past),
    ]
    result = repository.prune_expired_trials(conn, today=TODAY)
    assert sorted(result.value) == sorted([expired_booking["id"], expired_trial["id"]])
    assert [record["id"] for record in repository.read_state(conn)["lessons"]] == [record["id"] for record in kept]
    journal = {row["entity_id"]: dict(row) for row in conn.execute("SELECT * FROM change_log WHERE action = 'delete'")}
    assert (journal[expired_booking["id"]]["author"], journal[expired_booking["id"]]["lesson_type"]) == (
        "system", "project")


# --- Conflicts --------------------------------------------------------------------------------

def stored(record, lesson_id):
    return {**prepare_lesson(record)[0], "id": lesson_id, "version": 1}


def kinds(lessons, today=TODAY):
    return [(conflict["kind"], sorted(conflict["ids"])) for conflict in schedule_conflicts.find_conflicts(lessons, today)]


def test_a_booking_overlaps_only_by_room_and_its_dates():
    group = stored(lesson("group", start_time="12:30", end_time="13:30", teacher="Leitung", students="Frauen"), "g")
    same_room = stored(booking(), "b")
    other_room = stored(booking(room="1.10"), "c")  # same teacher and "group" text, another room
    assert kinds([group, same_room]) == [("room", ["b", "g"])]
    assert kinds([group, other_room]) == []
    dated = stored(booking(rental_dates=[NEXT_MONDAY]), "d")
    other_date = stored(booking(rental_dates=["2026-11-30"]), "e")
    assert kinds([dated, other_date]) == []
    assert kinds([dated, group]) == [("room", ["d", "g"])]
    rental = stored(lesson("rental", start_time="12:00", end_time="13:00", rental_dates=[NEXT_MONDAY]), "r")
    assert kinds([rental, other_date]) == [] and kinds([rental, dated]) == [("room", ["d", "r"])]


def test_legacy_export_writes_a_booking_as_a_rental():
    record = {**prepare_lesson(booking(rental_dates=[NEXT_MONDAY]))[0], "id": "b", "version": 1}
    block = legacy_export.managed_block(record)
    assert (block["lesson_type"], block["rental_dates"], block["id"]) == ("rental", [NEXT_MONDAY], "b")
