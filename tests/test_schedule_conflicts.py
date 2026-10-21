"""Phase 02: conflicts of database records by the canonical rental_conflicts rule.

The shared fixture is the one the optimizer-side checks (tests/test_rental_conflicts_dates.py,
including the OR-Tools run) use, so both sides answer every case the same way.
"""
import json
from datetime import date
from pathlib import Path

import pytest

from gear_xls.schedule_conflicts import conflicts_for, find_conflicts

ROOT = Path(__file__).resolve().parents[1]
TABLE = json.loads((ROOT / "tests/fixtures/rental_conflicts_cases.fixture").read_text(encoding="utf-8"))
TODAY = date.fromisoformat(TABLE["calculation_date"])


def stored(lesson_id, updates=None):
    """A database record of the fixture event: dates only of its own type, no duration."""
    data = {**TABLE["defaults"], **(updates or {}), "id": lesson_id}
    data.pop("duration")
    if data["lesson_type"] != "rental":
        data.pop("rental_dates")
    if data["lesson_type"] != "trial":
        data.pop("trial_dates")
    return data


@pytest.mark.parametrize("case", TABLE["cases"], ids=lambda case: case["name"])
def test_shared_fixture_cases(case):
    first, second = stored("first", case.get("first")), stored("second", case.get("second"))
    expected = [case["conflict"]] if case["conflict"] else []
    assert [conflict["kind"] for conflict in find_conflicts([first, second], TODAY)] == expected
    assert [conflict["kind"] for conflict in conflicts_for(second, [first, second], TODAY)] == expected


def lesson(lesson_id, start, end, teacher, room, students, **updates):
    return {"id": lesson_id, "lesson_type": "group", "building": "Villa", "day": "Mo", "room": room,
            "start_time": start, "end_time": end, "subject": "Fach", "teacher": teacher, "students": students,
            "color": None, "metadata": {}, "version": 1, **updates}


def test_teacher_room_group_and_adjacent_intervals():
    lessons = [
        lesson("a", "10:00", "11:00", "T", "1.01", "1A"),
        lesson("b", "10:30", "11:30", "T", "1.02", "2A"),
        lesson("c", "10:45", "11:15", "U", "1.01", "3A"),
        lesson("d", "10:15", "10:45", "V", "1.03", "1A+4B Kunst"),
        lesson("e", "11:00", "12:00", "T", "1.01", "5A"),  # adjacent to a
        lesson("f", "10:00", "11:00", "T", "1.01", "1A", day="Di"),
        lesson("g", "10:00", "11:00", "W", "2.01", "Max Muster", lesson_type="individual"),
        lesson("h", "10:30", "11:00", "X", "2.02", "Max Muster", lesson_type="nachhilfe"),
    ]
    found = {(conflict["kind"], frozenset(conflict["ids"]), conflict["start"], conflict["end"])
             for conflict in find_conflicts(lessons, TODAY)}
    assert found == {
        ("teacher", frozenset("ab"), "10:30", "11:00"),
        ("room", frozenset("ac"), "10:45", "11:00"),
        ("group", frozenset("ad"), "10:15", "10:45"),
        ("teacher", frozenset("be"), "11:00", "11:30"),
        ("room", frozenset("ce"), "11:00", "11:15"),
        ("group", frozenset("gh"), "10:30", "11:00"),  # students without digits are one group
    }
    assert {frozenset(item["ids"]) for item in conflicts_for(lessons[4], lessons, TODAY)} == {
        frozenset("be"), frozenset("ce")}
