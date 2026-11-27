"""Cards of a course still being planned lead to the portal's waitlist, not to a trial lesson.

The editor marks such a course by the group "Der Kurs befindet sich in der Planung"; a number
after it ("... Planung 1", "...Planung2") only keeps the editor's names unique. The portal
applies the same rule to the `group` field of the catalog, so the catalog JSON and the lesson
IDs stay as they are (portal reg_allgemein: WL-01, WL-02 in docs/domain/TRIAL_INTAKE_WAITLIST.md).
"""

import html
import re
import unicodedata

PLANNED_GROUP = 'Der Kurs befindet sich in der Planung'
_PLANNED_PREFIX = PLANNED_GROUP.casefold()

# Target path, German and Russian line of the card's link; the page shows the line of its
# language (public_ui/schedule_ui.js), both lines without a script.
_TRIAL_CTA = ('probestunde', 'Probestunde anfragen', 'Запросить пробное')
_WAITLIST_CTA = ('warteliste', 'Auf die Warteliste', 'В лист ожидания')


def _clean(group):
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFC', str(group or '')).strip())


def is_planned_group(group):
    """WL-01: after trim, NFC, collapsed spaces and casefold the group starts with the phrase."""
    return _clean(group).casefold().startswith(_PLANNED_PREFIX)


def planned_display_group(group):
    """The planned group without the editor's numeric suffix; other groups stay unchanged."""
    if not is_planned_group(group):
        return group
    rest = _clean(group)[len(PLANNED_GROUP):]
    return PLANNED_GROUP if re.fullmatch(r' ?\d*', rest) else PLANNED_GROUP + rest


def trial_intake_link_html(portal_origin, model):
    """The card's portal link: the waitlist for a planned course, a trial request otherwise."""
    path, german, russian = _WAITLIST_CTA if is_planned_group(model['group']) else _TRIAL_CTA
    url = html.escape(f'{portal_origin}/{path}?lesson={model["id"]}', quote=True)
    return (f'<a class="trial-intake-link" href="{url}"><span class="cta-de">{german}</span>'
            f'<span class="cta-ru">{russian}</span></a>')
