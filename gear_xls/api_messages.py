"""Texts of the schedule API refusals in the language of the session (gear_xls/i18n/api.json).

Validation details come from gear_xls.lesson_rules and the storage layer in English;
validation_message() gives the user a sentence of the dictionary and the API keeps the
original text as "detail".
"""
import re

from gear_xls import i18n

# Code of a refused write -> key of its text.
REFUSALS = {
    "FORBIDDEN": "api.refusal.forbidden",
    "ROOM_OCCUPIED": "api.refusal.room_occupied",
    "NOT_FOUND": "api.refusal.not_found",
    "VERSION_CONFLICT": "api.refusal.version_conflict",
    "EPOCH_CHANGED": "api.refusal.epoch_changed",
    "COLUMN_CHANGED": "api.refusal.column_changed",
}
COLUMN_REFUSALS = {
    "FORBIDDEN": "api.column.forbidden",
    "NOT_FOUND": "api.column.not_found",
}

_FIELDS = {
    "day": "api.field.day", "start_time": "api.field.start_time", "end_time": "api.field.end_time",
    "lesson_type": "api.field.lesson_type", "subject": "api.field.subject", "room": "api.field.room",
    "building": "api.field.building", "teacher": "api.field.teacher", "students": "api.field.students",
    "rental_dates": "api.field.rental_dates", "trial_dates": "api.field.trial_dates",
    "booking_dates": "api.field.booking_dates", "project": "api.field.project", "comment": "api.field.comment",
}
# English detail -> key; the named groups fill the text, a field name in its translation.
_TEXTS = (
    (r"(?:changes and )?expected_version required", "api.validation.version_missing"),
    (r"(?P<field>\w+) required", "api.validation.required"),
    (r"Invalid lesson_type", "api.validation.lesson_type"),
    (r"Invalid day", "api.validation.day"),
    (r"Sunday is allowed only for trial lessons", "api.validation.sunday"),
    (r"Sunday booking must contain at least one date", "api.validation.sunday_booking"),
    (r"booking_dates must include today or a future date", "api.validation.booking_past"),
    (r"project invalid", "api.validation.project_invalid"),
    (r"project is allowed only for project bookings", "api.validation.project_only_booking"),
    (r"comment is allowed only for project bookings", "api.validation.comment_only_booking"),
    (r"comment too long", "api.validation.comment_too_long"),
    (r"Project lesson_type cannot be changed", "api.validation.project_type_fixed"),
    (r"(?P<field>\w+) must be a string", "api.validation.not_text"),
    (r"(?P<field>start_time|end_time) invalid", "api.validation.time_format"),
    (r"end_time must be after start_time", "api.validation.end_before_start"),
    (r"(?P<field>\w+) must be a list", "api.validation.not_list"),
    (r"(?P<field>\w+) entries must be YYYY-MM-DD strings", "api.validation.date_format"),
    (r"(?P<field>\w+) contains invalid date: (?P<date>.+)", "api.validation.date_invalid"),
    (r"(?P<field>\w+) contains date (?P<date>\S+) not matching block day (?P<day>\S+)", "api.validation.date_weekday"),
    (r"Sunday rental must contain at least one date", "api.validation.sunday_rental"),
    (r"trial_dates must contain at least one date", "api.validation.trial_no_date"),
    (r"trial_dates must include today or a future date", "api.validation.trial_past"),
    (r"Rental lesson_type cannot be changed", "api.validation.rental_type_fixed"),
    (r"Group lesson_type cannot be changed", "api.validation.group_type_fixed"),
    (r"color invalid", "api.validation.color"),
    (r"metadata must be an object", "api.validation.metadata"),
    (r"unknown field: (?P<field>.+)", "api.validation.unknown_field"),
    (r"building, day, room required", "api.validation.place_required"),
)


def refusal(code, lang, messages=None):
    """The text of a refused write: of messages (code -> key) first, else of REFUSALS."""
    return i18n.t((messages or {}).get(code) or REFUSALS[code], lang)


def validation_message(detail, lang=i18n.DEFAULT_LANG):
    text = str(detail or "")
    for pattern, key in _TEXTS:
        match = re.fullmatch(pattern, text)
        if match:
            params = {name: i18n.t(_FIELDS[value], lang) if value in _FIELDS else value
                      for name, value in match.groupdict().items()}
            return i18n.t(key, lang, **params)
    return i18n.t("api.validation.other", lang, detail=text)
