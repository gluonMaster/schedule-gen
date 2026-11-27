"""Age range of a lesson for the age filter of the public schedule.

lesson_age_range is a port of lessonAgeRange of the trial-intake portal (reg_allgemein,
src/lib/trial-intake/age.ts, owner decision 2026-10-20); the cases of
tests/test_public_schedule_ui.py repeat those of the portal's age-holidays.test.ts. One addition:
"3Jahrige" (the subject of a planned group) gives three years where the portal finds no age.

filter_age_ranges gives the filter an upper bound where the portal has none (owner, 2026-11-20:
"ab 9J" of a children's group does not mean adults): see its docstring. The portal's age check
of a registration keeps its open ranges.
"""

import re
import unicodedata

_RANGE = re.compile(r'(?<![0-9])([0-9]{1,2})-([0-9]{1,2})J', re.ASCII)  # "3-4JC", "Tanz Do 10-11J"
_FROM = re.compile(r'\bab\s?([0-9]{1,2})\s?J', re.ASCII | re.IGNORECASE)  # "Tanz Mi ab 7J"
_SINGLE = re.compile(r'(?<![0-9-])([0-9]{1,2})J(?![a-z])', re.ASCII)  # "4J Log": four-year-olds
# Grade 1-12 and letter A-E ("3A", "Kunst Sa 1C+1D", "4D1"), or "1Kl".
_CLASS = re.compile(r'(?<![0-9A-Za-z])(1[0-2]|[1-9])(?:[A-E]|Kl)(?![A-Za-z])', re.ASCII)
# A planned class can stand in the subject field, spelled with a space: "2 E".
_SUBJECT_CLASS = re.compile(r'(?<![0-9A-Za-z])(1[0-2]|[1-9]) ?(?:[A-E]|Kl)(?![A-Za-z])', re.ASCII)
_JAHRIGE = re.compile(r'(?<![0-9])([0-9]{1,2}) ?-?J(?:ahrige|ährige|aehrige)', re.IGNORECASE)

# (min, max); max None: no upper limit. The owner's ages of subjects without one in the name.
SUBJECT_AGES = {
    'schach': (5, None),
    'soroban-abacus': (6, 9),
    'baby': (1, 3),
    'english': (6, None),
    'orchester': (6, None),
    'gitarre': (10, None),
    '1 e': (5, 6),  # a first grade still "in Planung"
}
GROUP_AGES = {
    'kunst mi': (10, None),
    'kunst sa': (8, None),
}


def _nfc(value):
    return unicodedata.normalize('NFC', str(value or ''))


def _key(text):
    return re.sub(r'\s+', ' ', text.strip()).lower()


def _named(text, classes=_CLASS):
    match = _RANGE.search(text)
    if match:
        return int(match[1]), int(match[2])
    match = _FROM.search(text)
    if match:
        return int(match[1]), None
    match = _SINGLE.search(text)
    if match:
        return int(match[1]), int(match[1])
    grades = [int(grade) for grade in classes.findall(text)]
    if grades:
        return min(grades) + 4, max(grades) + 5
    return None


def _subject_range(subject):
    """Only where nothing else applies: "English1" as English, then the subject's own name."""
    return SUBJECT_AGES.get(_key(re.sub(r'[0-9]', '', subject))) or _named(subject, _SUBJECT_CLASS)


def lesson_age_range(subject, group):
    """(min, max) in completed years, both inclusive, max None without a limit; None: unknown.

    What the group name states wins; an owner rule only adds a missing upper bound
    ("Mathe ab 6J" of Soroban 6-9 stays 6-9). A class group admits grades N + 4 to N + 5.
    """
    subject, group = _nfc(subject), _nfc(group)
    named = _named(group)
    owner = GROUP_AGES.get(_key(group)) or SUBJECT_AGES.get(_key(subject))
    if not named:
        result = owner or _subject_range(subject)
    elif named[1] is not None or owner is None or owner[1] is None or owner[1] < named[0]:
        result = named
    else:
        result = named[0], owner[1]
    if result is None:
        match = _JAHRIGE.search(group) or _JAHRIGE.search(subject)
        if match:
            result = int(match[1]), int(match[1])
    return result


# --- Upper bounds of the filter -------------------------------------------------------------
ADULT_FROM = 16   # "ab 16J" and older: adults too, no upper bound
NAMED_SPAN = 4    # "ab NJ" without a next group or a hint of the subject: N to N + 4
SCHOOL_MAX = 17   # an owner minimum without a name ("Schach" 5+, "Gitarre" 10+): up to 17
_KL_RANGE = re.compile(r'(?<![0-9])([0-9]{1,2}) ?- ?([0-9]{1,2}) ?Kl(?![a-z])')  # "Deutsch 3-4Kl"
_KL = re.compile(r'(?<![0-9-])([0-9]{1,2}) ?Kl(?![a-z])')


def _direction(group):
    """The first word of a group name ("Tanz Mi ab 7J" -> "tanz"); '' when it starts otherwise."""
    match = re.match(r'([^\W\d_]+)', _nfc(group).strip())
    return match[1].lower() if match else ''


def _subject_hint(subject):
    """The age a subject states itself: German school classes ("3-4Kl": 8-10), an age, a class."""
    subject = _nfc(subject)
    match = _KL_RANGE.search(subject) or _KL.search(subject)
    if match:
        return int(match[1]) + 5, int(match[match.lastindex]) + 6
    return _named(subject, _SUBJECT_CLASS)


def filter_age_ranges(lessons):
    """{(day, subject, group): (min, max) or None} for the age filter of the schedule.

    The portal's range, with an upper bound where it has none and the group is not for adults:
    - "ab NJ" in the group name ends at the upper bound its subject states ("Deutsch 3-4Kl" with
      "ab 9J": 9-10);
    - otherwise below the next "ab MJ" group of the same direction (first word of the name) on
      the same day ("Theater ab 11J" and "ab 17J": 11-16);
    - otherwise after NAMED_SPAN years;
    - an owner minimum of the subject or group without such a name ends at SCHOOL_MAX.
    """
    lessons = list(dict.fromkeys(lessons))
    ranges = {lesson: lesson_age_range(lesson[1], lesson[2]) for lesson in lessons}
    tiers = {}
    for (day, _, group), age in ranges.items():
        if age and age[1] is None and _FROM.search(_nfc(group)):
            tiers.setdefault((day, _direction(group)), set()).add(age[0])
    result = {}
    for (day, subject, group), age in ranges.items():
        if age and age[1] is None and age[0] < ADULT_FROM:
            low = age[0]
            if _FROM.search(_nfc(group)):
                higher = [start for start in tiers.get((day, _direction(group)), ()) if start > low]
                hint = _subject_hint(subject)
                if hint and hint[1] is not None and hint[1] >= low:
                    age = low, hint[1]
                elif higher:
                    age = low, min(higher) - 1
                else:
                    age = low, low + NAMED_SPAN
            else:
                age = low, max(low, SCHOOL_MAX)
        result[(day, subject, group)] = age
    return result
