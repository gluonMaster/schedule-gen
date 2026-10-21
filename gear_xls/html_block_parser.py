"""Reading activity blocks back from a generated editor page (schedule.html).

The generator writes each block as data-* attributes plus five lines:
subject, teacher, students, room and "HH:MM-HH:MM" (dates may follow).
"""
import json
import logging
import re
from html import unescape

logger = logging.getLogger(__name__)

ACTIVITY_BLOCK_PATTERN = re.compile(
    r"<div(?P<attrs>[^>]*class=['\"][^'\"]*activity-block[^'\"]*['\"][^>]*)>(?P<body>.*?)</div>",
    re.I | re.S,
)
_ATTR_PATTERN = re.compile(r"data-([\w-]+)=['\"]([^'\"]*)['\"]")


def _to_int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_activity_block(attrs_text, body):
    """Block fields as the generator wrote them, any lesson type.

    Returns None without a time line or with unreadable rental dates. The id is
    the data-block-id attribute (None for group blocks); lesson_type is the
    attribute as written, possibly empty.
    """
    attrs = {key: unescape(value) for key, value in _ATTR_PATTERN.findall(attrs_text)}
    lesson_type = (attrs.get("lesson-type") or "").strip()
    style_match = re.search(r"style=['\"]([^'\"]*)['\"]", attrs_text, re.I)
    color_match = (
        re.search(r"background-color\s*:\s*([^;]+)", style_match.group(1), re.I)
        if style_match
        else None
    )
    lines = [
        unescape(line)
        for line in (
            re.sub(r"<[^>]+>", "", raw_line).strip()
            for raw_line in re.split(r"<br\s*/?>", body, flags=re.I)
        )
    ]
    time_match = None
    time_index = -1

    for index in range(len(lines) - 1, -1, -1):
        time_match = re.fullmatch(
            r"(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})", lines[index]
        )
        if time_match:
            time_index = index
            break

    if time_index < 1:
        return None

    block = {
        "id": attrs.get("block-id"),
        "day": (attrs.get("day") or "").strip(),
        "building": (attrs.get("building") or "").strip(),
        "room": lines[time_index - 1].strip(),
        "start_time": time_match.group(1),
        "end_time": time_match.group(2),
        "subject": lines[0] if lines else "",
        "teacher": lines[1] if len(lines) > 1 else "",
        "students": lines[2] if len(lines) > 2 else "",
        "lesson_type": lesson_type,
    }

    if lesson_type == "trial":
        raw_trial_dates = attrs.get("trial-dates")
        if raw_trial_dates:
            try:
                parsed_trial_dates = json.loads(raw_trial_dates)
                if isinstance(parsed_trial_dates, list):
                    block["trial_dates"] = [str(item) for item in parsed_trial_dates if item is not None]
                else:
                    block["trial_dates"] = []
                    logger.warning("Skip invalid embedded trial-dates payload: %r", raw_trial_dates)
            except Exception as exc:
                block["trial_dates"] = []
                logger.warning("Failed to parse embedded trial-dates JSON: %s", exc)

    if color_match:
        block["color"] = color_match.group(1).strip()

    if lesson_type == "rental":
        try:
            block["rental_dates"] = json.loads(attrs.get("rental-dates") or "[]")
        except ValueError:
            return None

    if attrs.get("start-row") is not None:
        block["start_row"] = _to_int_or_none(attrs.get("start-row"))
    if attrs.get("row-span") is not None:
        block["row_span"] = _to_int_or_none(attrs.get("row-span"))

    return block


def iter_activity_blocks(html):
    """Parsed blocks of a page in document order; unreadable blocks are skipped."""
    for match in ACTIVITY_BLOCK_PATTERN.finditer(html):
        block = parse_activity_block(match.group("attrs"), match.group("body"))
        if block:
            yield block


_CONTAINER_PATTERN = re.compile(r"<div[^>]*class=['\"][^'\"]*\bschedule-container\b[^'\"]*['\"][^>]*>", re.I)
_HEADER_PATTERN = re.compile(r"<th\b[^>]*>", re.I)


def parse_room_columns(html):
    """(building, day, room) of every th[data-day][data-room] in each .schedule-container."""
    containers = list(_CONTAINER_PATTERN.finditer(html))
    columns = []
    for index, container in enumerate(containers):
        building = unescape(dict(_ATTR_PATTERN.findall(container.group(0))).get("building", "")).strip()
        end = containers[index + 1].start() if index + 1 < len(containers) else len(html)
        for header in _HEADER_PATTERN.finditer(html, container.end(), end):
            attrs = {key: unescape(value) for key, value in _ATTR_PATTERN.findall(header.group(0))}
            if "day" in attrs and "room" in attrs:
                columns.append((building, attrs["day"].strip(), attrs["room"].strip()))
    return columns
