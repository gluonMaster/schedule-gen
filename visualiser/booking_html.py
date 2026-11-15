"""Project bookings and dated rentals in the HTML of the visualiser.

A booking (lesson_type "project") is a card in the light shade of its project color, with
a border of that color and the project name as a badge on top; dated bookings and dated
rentals list their dates. The badge sits in the .lesson-subject line, so the search of the
page (subject, group, teacher, location) finds a booking by the project name too.

Only an HTML that contains such lessons gets the styles and lines of this module: an HTML
of group lessons alone (the public one) stays byte for byte as before. Comments of
bookings never reach the HTML.
"""

import html as html_lib
import math
import re
from datetime import date

from lesson_label_utils import get_lesson_type, label_text_or_empty

# The editor's neutral color of a key missing from projects.json, and its shade (TINT).
NEUTRAL_COLOR = '#78909c'
TINT = 0.82
_COLOR = re.compile(r'#[0-9a-fA-F]{6}')
_DATED_TYPES = ('rental', 'project')
_DATES_TITLE = 'Nur an diesen Terminen / Только в эти даты'

_STYLES = '''
            .lesson-subject.lesson-booking { order: -1; display: flex; align-items: center; gap: 6px;
                margin-bottom: 6px; font-size: 0.85rem; font-style: normal; color: inherit; }
            .lesson-project { flex: 0 1 auto; min-width: 0; padding: 1px 9px; border-radius: 999px;
                background: var(--project-color); color: #fff; font-size: 0.75rem; font-weight: 700;
                letter-spacing: 0.01em; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
            .lesson-booking-title { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis;
                white-space: nowrap; font-style: italic; color: #444; }
            .lesson-dates { font-size: 0.8rem; margin-bottom: 5px; overflow-wrap: anywhere; }
            '''


def _escape(value):
    return html_lib.escape(label_text_or_empty(value), quote=True)


def is_booking(lesson):
    return get_lesson_type(lesson) == 'project'


def booking_dates(lesson):
    """The dates of a dated rental or booking; [] for weekly ones and other types."""
    if get_lesson_type(lesson) not in _DATED_TYPES:
        return []
    return [str(value) for value in (lesson.get('rental_dates') or [])]


def format_dates(dates):
    """'05.10., 12.10.2026, 04.01.2027': the year after the last date of each year."""
    try:
        parsed = sorted(date.fromisoformat(value) for value in dates)
    except ValueError:  # the database checks the dates; show anything else as it is
        return ', '.join(dates)
    parts = []
    for index, day in enumerate(parsed):
        last_of_year = index + 1 == len(parsed) or parsed[index + 1].year != day.year
        parts.append(day.strftime('%d.%m.') + (str(day.year) if last_of_year else ''))
    return ', '.join(parts)


def dates_lines(lesson):
    """The line of the dates of a dated rental or booking: [] or [html]."""
    dates = booking_dates(lesson)
    if not dates:
        return []
    return [f'                <div class="lesson-dates" title="{html_lib.escape(_DATES_TITLE, quote=True)}">'
            f'📅 {html_lib.escape(format_dates(dates))}</div>']


def booking_styles(schedule_by_day):
    """[css] when the HTML has a booking or a dated rental, [] otherwise."""
    for lessons in schedule_by_day.values():
        if any(is_booking(lesson) or booking_dates(lesson) for lesson in lessons):
            return [_STYLES]
    return []


def project_color(lesson):
    color = label_text_or_empty(lesson.get('project_color'))
    return color.lower() if _COLOR.fullmatch(color) else NEUTRAL_COLOR


def shade(color):
    """The light shade of the editor (SchedGenProjectUI.fill): TINT of white."""
    value = int(color[1:], 16)
    channels = ((value >> 16) & 255, (value >> 8) & 255, value & 255)
    # Math.round of the editor: halves up.
    return '#' + ''.join(f'{math.floor(c + (255 - c) * TINT + 0.5):02x}' for c in channels)


def project_block_html(lesson):
    """The card of a booking; the same lines as other cards, the search needs them all."""
    color = project_color(lesson)
    key = label_text_or_empty(lesson.get('project'))
    name = label_text_or_empty(lesson.get('project_name')) or key
    subject = label_text_or_empty(lesson.get('subject'))
    participants, contact = (label_text_or_empty(lesson.get(field)) for field in ('group', 'teacher'))
    building = label_text_or_empty(lesson.get('building'))
    attributes = (f'data-group="{_escape(participants)}" data-teacher="{_escape(contact)}" '
                  f'data-building="{_escape(building)}" data-lesson-type="project" data-project="{_escape(key)}"')
    style = f'background-color: {shade(color)}; border-color: {color}; color: #000000; --project-color: {color};'
    title = ''
    if subject and subject.casefold() != name.casefold():
        title = f'<span class="lesson-booking-title">{_escape(subject)}</span>'
    lines = [
        f'            <div class="lesson-block" {attributes} style="{style}">',
        f'                <div class="lesson-subject lesson-booking"><span class="lesson-project" '
        f'title="Projekt / Проект: {_escape(name)}">{_escape(name)}</span>{title}</div>',
        f'                <div class="lesson-time">{_escape(lesson.get("start_time"))}-{_escape(lesson.get("end_time"))}</div>',
        *dates_lines(lesson),
        f'                <div class="lesson-group">{_escape(participants)}</div>',
        f'                <div class="lesson-teacher">{_escape(contact)}</div>',
        f'                <div class="lesson-location">{_escape(lesson.get("room"))}, {_escape(building)}</div>',
        '            </div>',
    ]
    return '\n'.join(lines)
