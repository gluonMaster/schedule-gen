"""Groups the trial-intake portal marks as full ("Belegt"), read once per export.

The public GET /probestunde/catalog of the portal returns the lessons of the published
schedule and closedLessonIds. The office closes a group by subject + group + weekday
(portal closedKey, reg_allgemein src/lib/trial-intake/closed.ts), so the exporter maps the
returned IDs back to these keys and applies them to the lessons it renders now: a closure
survives a new time, room or teacher, as on the portal.

Without a usable answer every card keeps its button, as before: the portal's form still
refuses a full group. The publication never waits longer than TIMEOUT for the portal.
"""

import json
import unicodedata
import urllib.request

CATALOG_PATH = '/probestunde/catalog'
TIMEOUT = 8
LIMIT = 2 * 1024 * 1024
_answers = {}


def closed_key(subject, group, weekday):
    """The portal's closedKey: trim, NFC and lower case of subject and group, the weekday 1..7."""
    def text(value):
        return unicodedata.normalize('NFC', str(value).strip()).lower()
    return text(subject), text(group), int(weekday)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect becomes an HTTPError: only the configured origin answers


def fetch_catalog(origin):
    """The parsed JSON of the portal's catalog endpoint (raises on any failure)."""
    request = urllib.request.Request(origin + CATALOG_PATH, headers={
        'Accept': 'application/json', 'User-Agent': 'SchedGen-Visualiser'})
    with urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT) as response:
        body = response.read(LIMIT + 1)
    if len(body) > LIMIT:
        raise ValueError('answer too large')
    return json.loads(body.decode('utf-8'))


def _keys_of(data):
    if not isinstance(data, dict):
        raise ValueError('not an object')
    lessons, ids = data.get('lessons'), data.get('closedLessonIds')
    if not isinstance(lessons, list) or not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise ValueError('lessons or closedLessonIds missing')
    keys = set()
    for lesson in lessons:
        if not isinstance(lesson, dict) or lesson.get('id') not in ids:
            continue
        subject, group, weekday = (lesson.get(name) for name in ('subject', 'group', 'weekday'))
        if not isinstance(subject, str) or not isinstance(group, str) or not isinstance(weekday, int):
            raise ValueError('malformed lesson')
        keys.add(closed_key(subject, group, weekday))
    return keys


def closed_keys(origin):
    """closed_key tuples of the full groups, or None when the portal gave no usable answer."""
    if origin not in _answers:
        try:
            keys = _keys_of(fetch_catalog(origin))
            print(f'Портал пробных: укомплектованных групп — {len(keys)}; у их карточек нет кнопки пробного.')
        except Exception as error:  # the schedule is published anyway, with every button
            keys = None
            print(f'Портал пробных не ответил ({type(error).__name__}): кнопки пробного оставлены у всех групп.')
        _answers[origin] = keys
    return _answers[origin]
