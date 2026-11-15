"""Room occupancy report (/rooms, /api/rooms/availability) from the schedule database.

All lessons, configured rooms (catalogs rooms_Villa / rooms_Kolibri) come from one
read transaction. Trials and dated project bookings whose dates have all passed are left
out without deleting them: the change feed cleans them up. A booking slot carries its
project, its name and color (gear_xls.projects); the viewer (gear_xls.access) decides
whether names of pupils are shown.
"""
import re

from gear_xls import projects as project_list
from gear_xls import schedule_view
from gear_xls.day_constants import DAY_TO_WEEKDAY
from gear_xls.lesson_rules import is_expired
from gear_xls.runtime_paths import get_database_path
from gear_xls.schedule_view import natural_key
from gear_xls.storage import repository
from gear_xls.storage.db import open_db

BUILDING_ORDER = ["Villa", "Kolibri"]
DAY_ORDER = dict(DAY_TO_WEEKDAY)


def _configured_rooms(catalog) -> dict[str, list[str]]:
    return {building: sorted(catalog.get(f"rooms_{building}", []), key=natural_key)
            for building in BUILDING_ORDER}


def _sort_building_names(building_names) -> list[str]:
    order_index = {name: index for index, name in enumerate(BUILDING_ORDER)}
    return sorted(
        building_names,
        key=lambda name: (order_index.get(name, len(BUILDING_ORDER)), str(name).casefold()),
    )


def _parse_time(t: str) -> int:
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", (t or "").strip())
    if not match:
        return -1
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        return -1
    return hour * 60 + minute


def _format_time(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _slot(lesson, project_info):
    slot = {
        "start": lesson["start_time"],
        "end": lesson["end_time"],
        "subject": lesson["subject"],
        "students": lesson["students"],
        "teacher": lesson["teacher"],
        "lesson_type": lesson["lesson_type"],
        "rental_dates": list(lesson.get("rental_dates") or []),
        "trial_dates": list(lesson.get("trial_dates") or []),
    }
    if lesson.get("students_hidden"):
        slot["students_hidden"] = True
    if lesson["lesson_type"] == "project":
        # A project missing in projects.json is shown by its key, without a color.
        info = project_info.get(lesson.get("project")) or {}
        slot.update(project=lesson.get("project"), project_name=info.get("name") or lesson.get("project"),
                    project_label=info.get("label") or lesson.get("project"), project_color=info.get("color"))
    return slot


def compute_availability(state=None, today=None, viewer=None, projects=None) -> dict:
    """Occupied slots by building, day and room; state = repository.read_state() or None to read it.

    viewer: the gear_xls.access.Access of the user (None: everything is shown); projects: the
    project list (None: projects.json).
    """
    if state is None:
        with open_db(get_database_path()) as conn:
            state = repository.read_state(conn)
    today = today or schedule_view.local_today()
    project_info = project_list.by_key(projects)
    buildings, spans = {}, []
    for building, rooms in _configured_rooms(state["catalog"]).items():
        bucket = buildings.setdefault(building, {"rooms": set(), "days": {}})
        bucket["rooms"].update(rooms)
    for lesson in state["lessons"]:
        if is_expired(lesson, today):
            continue
        if viewer is not None:
            lesson = viewer.view_lesson(lesson)
        building, day, room = lesson["building"], lesson["day"], lesson["room"]
        start_min, end_min = _parse_time(lesson["start_time"]), _parse_time(lesson["end_time"])
        spans.append((start_min, end_min))
        bucket = buildings.setdefault(building, {"rooms": set(), "days": {}})
        bucket["rooms"].add(room)
        room_slots = bucket["days"].setdefault(day, {}).setdefault(room, [])
        room_slots.append(_slot(lesson, project_info))
    if spans:
        grid_start = min(start for start, _ in spans)
        grid_end = max(end for _, end in spans)
        grid_start -= grid_start % 15
        grid_end += (15 - grid_end % 15) % 15
        grid_end = max(grid_end, 1200)
    else:
        grid_start, grid_end = 480, 1200
    sorted_buildings = {}
    sorted_building_names = _sort_building_names(buildings.keys())
    for building in sorted_building_names:
        day_map = {}
        for day in sorted(buildings[building]["days"], key=lambda value: (DAY_ORDER.get(value, 99), value)):
            room_map = {}
            for room, slots in buildings[building]["days"][day].items():
                room_map[room] = sorted(slots, key=lambda slot: _parse_time(slot["start"]))
            day_map[day] = room_map
        sorted_buildings[building] = {
            "rooms": sorted(buildings[building]["rooms"], key=natural_key),
            "days": day_map,
        }
    return {
        "buildings": sorted_buildings,
        "building_order": sorted_building_names,
        "grid_start": _format_time(grid_start),
        "grid_end": _format_time(grid_end),
    }
