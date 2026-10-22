"""Read model of the editor data: room columns, sorted catalogs and the calculation date."""
import re
from datetime import date

from gear_xls import schedule_conflicts
from gear_xls.day_constants import WEB_EDITOR_DAYS
from gear_xls.utils import room_sort_key

BUILDINGS = ("Villa", "Kolibri")


def local_today():
    """Local date of trial expiry and rental conflicts (the API and the room report)."""
    return date.today()


def natural_key(value):
    """Case-insensitive natural sort key (e.g. '2' < '10')."""
    key = []
    for part in re.findall(r"\d+|\D+", (value or "").strip()):
        key.append((0, int(part)) if part.isdigit() else (1, part.casefold()))
    return tuple(key)


def _room_order(room):
    # room_sort_key gives (floor, number) or (inf, name); keep numbers and names apart.
    floor, number = room_sort_key(room)
    return (floor, 1, 0, number) if isinstance(number, str) else (floor, 0, number, room)


def room_columns(lessons, explicit_columns):
    """[{building, day, room}] by building, day and room order.

    A column is an explicit one or the room of a lesson. A day without columns gets
    the first room of its building, as the generated editor page did.
    """
    rooms = {}
    for item in list(explicit_columns) + list(lessons):
        rooms.setdefault((item["building"], item["day"]), set()).add(item["room"])
    buildings = list(BUILDINGS) + sorted({building for building, _ in rooms} - set(BUILDINGS))
    columns = []
    for building in buildings:
        building_rooms = set().union(*(names for (name, _), names in rooms.items() if name == building))
        default = [min(building_rooms, key=_room_order)] if building_rooms else []
        for day in WEB_EDITOR_DAYS:
            day_rooms = sorted(rooms.get((building, day), ()), key=_room_order) or default
            columns.extend({"building": building, "day": day, "room": room} for room in day_rooms)
    return columns


def sorted_catalog(catalog):
    return {key: sorted(values, key=natural_key) for key, values in catalog.items()}


def publication_view(mark, data_version, role):
    """The last publication for the admin, None for other roles: when, by whom and whether
    the data changed after it (published_at None: nothing was published from the database)."""
    if role != "admin":
        return None
    if not mark:
        return {"published_at": None, "published_by": None, "data_version": None, "changes_after": False}
    return {
        "published_at": mark["published_at"],
        "published_by": mark["published_by"],
        "data_version": mark["data_version"],
        "changes_after": data_version > mark["data_version"],
    }


def snapshot(state, role=None):
    """The answer of GET /api/schedule (without "ok") for one read of the database."""
    today = local_today()
    return {
        "epoch": state["epoch"],
        "data_version": state["data_version"],
        "lessons": state["lessons"],
        "columns": room_columns(state["lessons"], state["columns"]),
        "conflicts": schedule_conflicts.find_conflicts(state["lessons"], today),
        "catalog": sorted_catalog(state["catalog"]),
        "server_date": today.isoformat(),
        "last_publication": publication_view(state["last_publication"], state["data_version"], role),
    }
