"""The interactive layer of the schedule HTML: German and Russian, search by several words,
an age filter, the new (planned) groups, links to a chosen set of cards and the mark of the
groups the trial-intake portal reports as full.

The static markup of the cards stays German and as before: the portal's local import compares
the text of .day-header, .lesson-group, .lesson-teacher and the other lines. Python adds data
attributes and the bilingual CTA; public_ui/schedule_ui.js translates and filters in the
browser and builds its controls into TOOLBAR.
"""

import html as html_lib
import re
import unicodedata
from pathlib import Path

from lesson_age import filter_age_ranges
from lesson_label_utils import get_lesson_type, label_text_or_empty, lesson_language_note
from planned_lessons import PLANNED_GROUP, is_planned_group, trial_intake_link_html
from trial_intake_status import closed_key, closed_keys

_ASSETS = Path(__file__).resolve().parent / 'public_ui'
DEFAULT_TITLE = 'Stundenplan'
TOOLBAR = '    <div id="sp-controls" class="sp-controls"></div>'
# The portal's own words for a full group (reg_allgemein trial-intake i18n closedTitle).
_CLOSED = ('Diese Gruppe ist bereits belegt', 'Эта группа уже укомплектована')
_NEW_BADGE = 'Neue Gruppe'


def _escape(value):
    return html_lib.escape(str(value), quote=True)


def _text(value):
    return unicodedata.normalize('NFC', label_text_or_empty(value))


def styles():
    return (_ASSETS / 'schedule_ui.css').read_text(encoding='utf-8')


def script():
    source = (_ASSETS / 'schedule_ui.js').read_text(encoding='utf-8')
    if '</script' in source.lower():
        raise ValueError('schedule_ui.js must not contain a closing script tag')
    return f'    <script>\n{source}\n    </script>'


def title_attribute(title):
    """The default title is translated; a title of the configuration stays as it is."""
    return ' data-i18n="title"' if title == DEFAULT_TITLE else ''


def day_header(day, name, part=''):
    """The header of a day column; part "1/2" of a split day is kept for the translation."""
    label = f'{name} ({part})' if part else name
    part_attribute = f' data-day-part="{_escape(part)}"' if part else ''
    return f'            <div class="day-header" data-day="{_escape(day)}"{part_attribute}>{_escape(label)}</div>'


def footer(stamp):
    return f'    <div class="footer" data-stamp="{_escape(stamp)}">Stand: {_escape(stamp)}</div>'


class PageContext:
    """What the cards of one export share: the full groups of the portal and the filter ages."""

    def __init__(self, schedule_by_day, cta_enabled, portal_origin):
        # Keys of full groups; none without CTA or without an answer of the portal.
        self.full_keys = (closed_keys(portal_origin) or set()) if cta_enabled and portal_origin else set()
        # The same normalization as catalog_lesson, so a card finds its range by its model.
        self.ages = filter_age_ranges(
            (day, _text(lesson.get('subject')), _text(lesson.get('group')))
            for day, lessons in schedule_by_day.items() for lesson in lessons
            if get_lesson_type(lesson) == 'group')

    def is_full(self, model):
        return bool(model and self.full_keys) and closed_key(
            model['subject'], model['group'], model['weekday']) in self.full_keys

    def card_attributes(self, day, model, full):
        """Data attributes of a card: its day, and for a public group lesson its age, plan and closure."""
        attributes = [f'data-day="{_escape(day)}"']
        if model:
            age = self.ages.get((day, model['subject'], model['group']))
            if age:
                attributes.append(f'data-age-min="{age[0]}"')
                if age[1] is not None:
                    attributes.append(f'data-age-max="{age[1]}"')
            if is_planned_group(model['group']):
                attributes.append('data-planned="1"')
            if full:
                attributes.append('data-closed="1"')
        return ' ' + ' '.join(attributes)


def badge_line(model):
    """The "new group" badge on top of a planned card, or ''."""
    if not model or not is_planned_group(model['group']):
        return ''
    return f'                <div class="lesson-badge" data-i18n="newBadge">{_NEW_BADGE}</div>'


def group_attribute(shown_group):
    """The planned label ("...Planung", "...Planung.") is translated; other names are data and stay."""
    rest = shown_group[len(PLANNED_GROUP):] if shown_group.startswith(PLANNED_GROUP) else None
    return ' data-i18n="planned"' if rest is not None and re.fullmatch(r'[\s.!…]*', rest) else ''


def language_line(lesson):
    """The line "auf Russisch" of a theatre card, or ''. The search of the page leaves it out."""
    note = lesson_language_note(lesson)
    return f'                <div class="lesson-language" data-i18n="inRussian">{_escape(note)}</div>' if note else ''


def age_span(age_label):
    if not age_label:
        return ''
    years = re.search(r'\d+', age_label)[0]
    return f' <span class="lesson-age" data-age-from="{years}">· {_escape(age_label)}</span>'


def cta_html(portal_origin, model, full):
    """The portal link of the card; a full group gets the portal's notice instead of a link."""
    if not full:
        return trial_intake_link_html(portal_origin, model)
    german, russian = (_escape(text) for text in _CLOSED)
    return (f'<div class="trial-intake-closed"><span class="cta-de">{german}</span>'
            f'<span class="cta-ru">{russian}</span></div>')
