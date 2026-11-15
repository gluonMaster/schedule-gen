"""Conflicts between stored lessons by the canonical rule rental_conflicts.fixed_conflict_type.

The rule is shared with the optimizer diagnostics; this module only adapts database
records to it and enumerates the pairs of each day. A conflict is
{kind: teacher|room|group, ids: [id, id], day, start, end}, where start-end is the
overlap of the two lessons. The calculation date is the local today.
"""
import os
import sys
from datetime import date
from itertools import combinations

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(THIS_DIR)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from gear_xls.day_constants import DAY_TO_WEEKDAY
from rental_conflicts import fixed_conflict_type, group_names


def _minutes(clock):
    hours, minutes = clock.split(":")
    return int(hours) * 60 + int(minutes)


class _Event:
    """The attributes fixed_conflict_type reads, taken from one lesson record.

    A project booking is a room booking like a rental: the rule gets it as a rental (only the
    room counts, its dates are rental_dates), so rental_conflicts and the optimizer stay as they are.
    """

    def __init__(self, lesson):
        self.id = lesson["id"]
        self.lesson_type = "rental" if lesson["lesson_type"] == "project" else lesson["lesson_type"]
        self.building = lesson["building"]
        self.day = lesson["day"]
        self.start_time = lesson["start_time"]
        self.end_time = lesson["end_time"]
        self.duration = _minutes(self.end_time) - _minutes(self.start_time)
        self.teacher = lesson.get("teacher") or ""
        self.possible_rooms = [lesson["room"]]
        self.rental_dates = lesson.get("rental_dates") or []
        self.trial_dates = lesson.get("trial_dates") or []
        # Same tokens as reader.ScheduleClass.get_groups; a rental (and a booking) has no groups.
        self._groups = [] if self.lesson_type == "rental" else group_names(lesson.get("students") or "")

    def get_groups(self):
        return self._groups


def _conflict(kind, first, second):
    return {
        "kind": kind,
        "ids": [first.id, second.id],
        "day": first.day,
        "start": max(first.start_time, second.start_time),
        "end": min(first.end_time, second.end_time),
    }


def _sort_key(conflict):
    return DAY_TO_WEEKDAY.get(conflict["day"], 7), conflict["start"], conflict["ids"]


def find_conflicts(lessons, today=None):
    """Every conflicting pair among the lessons."""
    today = today or date.today()
    by_day = {}
    for lesson in lessons:
        by_day.setdefault(lesson["day"], []).append(_Event(lesson))
    found = []
    for events in by_day.values():
        for first, second in combinations(events, 2):
            kind = fixed_conflict_type(first, second, today)
            if kind:
                found.append(_conflict(kind, first, second))
    return sorted(found, key=_sort_key)


def conflicts_for(lesson, lessons, today=None):
    """Conflicts of one lesson with the other lessons."""
    today = today or date.today()
    event = _Event(lesson)
    found = []
    for other in lessons:
        if other["id"] == lesson["id"] or other["day"] != lesson["day"]:
            continue
        other_event = _Event(other)
        kind = fixed_conflict_type(event, other_event, today)
        if kind:
            found.append(_conflict(kind, event, other_event))
    return sorted(found, key=_sort_key)
