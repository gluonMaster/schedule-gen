"""Pure checks and normalization of schedule lesson records.

Used by the SQLite storage (gear_xls.storage) and the migration of the former editor
files. Checks return an error text or None and may
normalize date lists in place; nothing here reads or writes files.
"""
import re
from datetime import date, datetime

from gear_xls.day_constants import DAY_TO_WEEKDAY, TRIAL_ONLY_DAYS, WEB_EDITOR_DAY_SET
from gear_xls.lesson_type_utils import is_legacy_rental_subject, validate_rental_dates

MANAGED_TYPES = frozenset({"individual", "nachhilfe", "trial", "rental", "project"})
LESSON_TYPES = MANAGED_TYPES | {"group"}
# Room bookings: their dates are rental_dates (empty = weekly). A project booking is a
# booking of one project (field "project") with an optional comment.
BOOKING_TYPES = frozenset({"rental", "project"})
# Role -> lesson types it may create, change and delete. The only copy of this table.
ROLE_ALLOWED_TYPES = {
    "admin": LESSON_TYPES,
    "editor": frozenset({"individual", "nachhilfe", "trial", "project"}),
    "organizer": frozenset({"rental"}),
    "manager": frozenset({"project"}),
    "project_lead": frozenset({"project"}),
}
# Roles with the bookings of every project; a project_lead has the projects of its user.
ALL_PROJECTS_ROLES = frozenset({"admin", "editor", "manager"})
# Roles whose saves may not create a new overlap (refused as ROOM_OCCUPIED).
STRICT_BOOKING_ROLES = frozenset({"project_lead"})
# Roles that are not shown the names of pupils: the students of these types and the groups catalog.
HIDE_STUDENTS_ROLES = frozenset({"project_lead"})
STUDENT_NAME_TYPES = frozenset({"individual", "nachhilfe", "trial"})
# Roles that may add catalog values; bookings never fill the catalogs.
CATALOG_ROLES = frozenset({"admin", "editor", "organizer"})
PROJECT_KEY_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
# Fields of project bookings only.
PROJECT_FIELDS = ("project", "comment")
COMMENT_MAX_LENGTH = 1000
REQUIRED_FIELDS = ("day", "start_time", "end_time", "lesson_type", "subject", "room", "building")
OPTIONAL_TEXT_FIELDS = ("teacher", "students")
DEFAULT_RENTAL_SUBJECT = "Vermietung"
SUNDAY_ERROR = "Sunday is allowed only for trial lessons"
SUNDAY_BOOKING_ERROR = "Sunday booking must contain at least one date"
TRIAL_EXPIRED_ERROR = "trial_dates must include today or a future date"
BOOKING_EXPIRED_ERROR = "booking_dates must include today or a future date"
RENTAL_TYPE_CHANGE_ERROR = "Rental lesson_type cannot be changed"
PROJECT_TYPE_CHANGE_ERROR = "Project lesson_type cannot be changed"
GROUP_TYPE_CHANGE_ERROR = "Group lesson_type cannot be changed"
ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CLOCK_PATTERN = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")
_HEX_COLOR = re.compile(r"#([0-9a-f]{6}|[0-9a-f]{3})", re.I)
_RGB_COLOR = re.compile(r"rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)", re.I)


def allowed_types(role):
    return ROLE_ALLOWED_TYPES.get(role, frozenset())


def normalize_text_fields(block):
    """Copy with stripped string values; an empty rental subject gets the default one."""
    normalized = {}
    for key, value in (block or {}).items():
        normalized[key] = value.strip() if isinstance(value, str) else value
    if normalized.get("lesson_type") == "rental" and not normalized.get("subject"):
        normalized["subject"] = DEFAULT_RENTAL_SUBJECT
    return normalized


def required_field_error(block):
    for field in REQUIRED_FIELDS:
        if not isinstance(block.get(field), str) or not block[field].strip():
            return f"{field} required"
    return None


def sunday_error(day, lesson_type):
    if day in TRIAL_ONLY_DAYS and lesson_type not in ("trial", "rental", "project"):
        return SUNDAY_ERROR
    return None


def project_fields_error(block):
    """Project key and comment: only project bookings have them; normalizes the block in place.

    The key must have the form of PROJECT_KEY_PATTERN; whether the project exists is the API's
    check (gear_xls.projects), so a restored backup never depends on the current project list.
    A project booking keeps no color of its own: the project gives it.
    """
    comment = block.get("comment")
    comment = "" if comment is None else comment
    if not isinstance(comment, str):
        return "comment must be a string"
    if block["lesson_type"] != "project":
        if block.get("project") not in (None, ""):
            return "project is allowed only for project bookings"
        if comment:
            return "comment is allowed only for project bookings"
        block.pop("project", None)
        block.pop("comment", None)
        return None
    key = block.get("project")
    if not isinstance(key, str) or not key:
        return "project required"
    if not PROJECT_KEY_PATTERN.fullmatch(key):
        return "project invalid"
    if len(comment) > COMMENT_MAX_LENGTH:
        return "comment too long"
    block["comment"] = comment
    block["color"] = None
    return None


def optional_text_error(block):
    for field in OPTIONAL_TEXT_FIELDS:
        if field in block and not isinstance(block[field], str):
            return f"{field} must be a string"
    return None


def time_range_error(start_time, end_time):
    for field, value in (("start_time", start_time), ("end_time", end_time)):
        if not isinstance(value, str) or not CLOCK_PATTERN.fullmatch(value):
            return f"{field} invalid"
    if end_time <= start_time:
        return "end_time must be after start_time"
    return None


def normalize_rental_dates(block):
    """Check the booking dates against the day (empty = weekly) and store them sorted, unique.

    Rentals and project bookings share the rule; the errors of a project booking speak of
    booking_dates, so the user does not read about a rental.
    """
    dates = block.get("rental_dates", [])
    error = validate_rental_dates(block["day"], dates)
    if error and block["lesson_type"] == "project":
        return SUNDAY_BOOKING_ERROR if error.startswith("Sunday rental") else error.replace(
            "rental_dates", "booking_dates")
    if error:
        return error
    block["rental_dates"] = sorted(set(dates))
    return None


def normalize_trial_dates(block):
    """Check trial_dates against the day and store them sorted, unique and non-empty."""
    dates = block.get("trial_dates", [])
    if not isinstance(dates, list):
        return "trial_dates must be a list"
    expected_weekday = DAY_TO_WEEKDAY[block["day"]]
    normalized_dates = []
    seen_dates = set()
    for d in dates:
        if not isinstance(d, str) or not ISO_DATE_PATTERN.fullmatch(d):
            return "trial_dates entries must be YYYY-MM-DD strings"
        try:
            parsed_date = datetime.strptime(d, "%Y-%m-%d")
        except ValueError:
            return f"trial_dates contains invalid date: {d}"
        if parsed_date.weekday() != expected_weekday:
            return f"trial_dates contains date {d} not matching block day {block['day']}"
        if d not in seen_dates:
            seen_dates.add(d)
            normalized_dates.append(d)
    if not normalized_dates:
        return "trial_dates must contain at least one date"
    block["trial_dates"] = sorted(normalized_dates)
    return None


def type_change_error(old_type, new_type):
    """Rental stays rental; a project booking stays one; group never becomes a managed type or back."""
    if old_type == new_type:
        return None
    if old_type == "rental":
        return RENTAL_TYPE_CHANGE_ERROR
    if "project" in (old_type, new_type):
        return PROJECT_TYPE_CHANGE_ERROR
    if (old_type == "group") != (new_type == "group"):
        return GROUP_TYPE_CHANGE_ERROR
    return None


def managed_origin_marker(block):
    """Name of the marker that shows a managed/rental origin of a group-labelled block, or None."""
    if block.get("block_id"):
        return "block_id"
    if block.get("source_layer") == "individual":
        return "source_layer"
    if block.get("rental_dates") is not None or block.get("rental_dates_json"):
        return "rental_dates"
    if is_legacy_rental_subject(block.get("subject")):
        return "legacy_rental_subject"
    return None


def validate_lesson(block):
    """Full check of one stored lesson of any type; normalizes its date lists in place.

    Unlike the editor layer check, it covers group (Mo-Sa, required subject, room,
    building and time) and requires a valid "HH:MM" time range for every type.
    Dates of a foreign type are dropped, as the editor layer does; a project key or a
    comment of another type is an error.
    """
    error = required_field_error(block)
    if error:
        return error
    if block["lesson_type"] not in LESSON_TYPES:
        return "Invalid lesson_type"
    if block["day"] not in WEB_EDITOR_DAY_SET:
        return "Invalid day"
    error = (sunday_error(block["day"], block["lesson_type"]) or optional_text_error(block)
             or time_range_error(block["start_time"], block["end_time"]) or project_fields_error(block))
    if error:
        return error
    if block["lesson_type"] in BOOKING_TYPES:
        error = normalize_rental_dates(block)
    else:
        block.pop("rental_dates", None)
    if not error and block["lesson_type"] == "trial":
        error = normalize_trial_dates(block)
    elif block["lesson_type"] != "trial":
        block.pop("trial_dates", None)
    return error


def normalize_color(value):
    """'#rrggbb' for a hex or rgb() color, None for an empty value; ValueError otherwise."""
    text = str(value or "").strip()
    if not text:
        return None
    match = _HEX_COLOR.fullmatch(text)
    if match:
        digits = match.group(1).lower()
        if len(digits) == 3:
            digits = "".join(char * 2 for char in digits)
        return "#" + digits
    match = _RGB_COLOR.fullmatch(text)
    if match and all(int(part) <= 255 for part in match.groups()):
        return "#" + "".join(f"{int(part):02x}" for part in match.groups())
    raise ValueError(f"Unsupported color: {text}")


def parse_iso_date_or_none(value):
    if not isinstance(value, str) or not ISO_DATE_PATTERN.fullmatch(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def eligible_trial_dates_for_cleanup(block):
    if not isinstance(block, dict):
        return None
    if block.get("lesson_type") != "trial":
        return None
    if is_legacy_rental_subject(block.get("subject")):
        return None

    trial_dates = block.get("trial_dates")
    if not isinstance(trial_dates, list) or not trial_dates:
        return None

    day = str(block.get("day", "")).strip()
    expected_weekday = DAY_TO_WEEKDAY.get(day)
    if expected_weekday is None:
        return None

    parsed_dates = []
    for value in trial_dates:
        parsed = parse_iso_date_or_none(value)
        if parsed is None:
            return None
        if parsed.weekday() != expected_weekday:
            return None
        parsed_dates.append(parsed)

    return parsed_dates


def is_expired_trial(block, today: date):
    """A trial whose dates are all valid and before today (local date)."""
    parsed_dates = eligible_trial_dates_for_cleanup(block)
    if not parsed_dates:
        return False
    return max(parsed_dates) < today


def is_expired_booking(block, today: date):
    """A dated project booking whose dates are all valid and before today; weekly ones never
    expire. Rentals keep past dates (no cleanup)."""
    if not isinstance(block, dict) or block.get("lesson_type") != "project":
        return False
    dates = block.get("rental_dates")
    if not isinstance(dates, list) or not dates:
        return False
    parsed_dates = [parse_iso_date_or_none(value) for value in dates]
    if any(parsed is None for parsed in parsed_dates):
        return False
    return max(parsed_dates) < today


def is_expired(block, today: date):
    """What the cleanup removes: an expired trial or an expired dated project booking."""
    return is_expired_trial(block, today) or is_expired_booking(block, today)


def expired_error(block, today: date):
    """The refusal of a trial or a project booking saved with all its dates passed, or None."""
    if is_expired_trial(block, today):
        return TRIAL_EXPIRED_ERROR
    if is_expired_booking(block, today):
        return BOOKING_EXPIRED_ERROR
    return None
