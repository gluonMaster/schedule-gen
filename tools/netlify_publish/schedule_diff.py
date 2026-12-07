"""Comparing two versions of the public schedule HTML (Stundenplan_Gruppen.html).

The page carries a generation stamp ("Stand: 07.12.2026 15:54") that changes on every
publication, so versions are compared without it. The course list comes from the
embedded catalog <script id="trial-intake-catalog">.
"""
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field

STAMP_RE = re.compile(r"Stand: \d{2}\.\d{2}\.\d{4} \d{2}:\d{2}")
STAMP_ATTR_RE = re.compile(r'data-stamp="[^"]*"')
CATALOG_RE = re.compile(
    r'<script type="application/json" id="trial-intake-catalog">(.*?)</script>', re.S)
WEEKDAYS = {1: "Mo", 2: "Di", 3: "Mi", 4: "Do", 5: "Fr", 6: "Sa", 7: "So"}
FIELDS = ("weekday", "start", "end", "subject", "group", "teacher", "room", "building")
LABELS = {"weekday": "день", "start": "начало", "end": "конец", "subject": "предмет",
          "group": "группа", "teacher": "преподаватель", "room": "кабинет", "building": "здание"}
SAME_COURSE_FIELDS = 5   # of the 8 FIELDS: rows this similar are one changed course
MIN_SIZE = 10_000
SECTION_LIMIT = 15
DROP_WARNING_SHARE = 0.7


@dataclass
class Comparison:
    same: bool
    key: str                      # hash of the new version without the stamp
    live_stand: str
    local_stand: str
    lines: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def normalize(html):
    html = html.replace("\r\n", "\n")
    html = STAMP_RE.sub("Stand: -", html)
    return STAMP_ATTR_RE.sub('data-stamp=""', html)


def content_key(html):
    return hashlib.sha1(normalize(html).encode("utf-8")).hexdigest()


def stand(html):
    match = STAMP_RE.search(html)
    return match.group(0)[len("Stand: "):] if match else "неизвестно"


def lessons(html):
    """Courses of the catalog, or None when the catalog is missing or broken."""
    match = CATALOG_RE.search(html)
    if not match:
        return None
    try:
        items = json.loads(match.group(1)).get("lessons")
    except (ValueError, AttributeError):
        return None
    return items if isinstance(items, list) else None


def validate(html):
    """Problems that forbid publishing the file (an empty list when it looks whole)."""
    problems = []
    if len(html) < MIN_SIZE:
        problems.append(f"файл слишком маленький ({len(html)} символов)")
    if not html.rstrip().lower().endswith("</html>"):
        problems.append("файл обрывается (нет </html>) — возможно, OneDrive ещё не докачал его")
    found = lessons(html)
    if not found:
        problems.append("в файле нет каталога курсов или он повреждён")
    return problems


def _row(lesson):
    return tuple(str(lesson.get(name, "") or "") for name in FIELDS)


def _place(row):
    values = dict(zip(FIELDS, row))
    return ", ".join(v for v in (values["room"], values["building"]) if v)


def _day(value):
    return WEEKDAYS.get(int(value), value) if value.isdigit() else value


def _when(row):
    values = dict(zip(FIELDS, row))
    return f"{_day(values['weekday'])} {values['start']}–{values['end']}"


def _describe(row):
    values = dict(zip(FIELDS, row))
    parts = [_when(row), values["subject"], values["group"], values["teacher"], _place(row)]
    return " · ".join(p for p in parts if p)


def _section(title, items):
    if not items:
        return []
    lines = [f"{title} ({len(items)}):"]
    lines += [f"  {item}" for item in items[:SECTION_LIMIT]]
    if len(items) > SECTION_LIMIT:
        lines.append(f"  … и ещё {len(items) - SECTION_LIMIT}")
    return lines


def _pairs(removed, added):
    """Pairs (old, new) of one course that changed: the most similar rows first."""
    scored = sorted(((sum(a == b for a, b in zip(old, new)), i, j)
                     for i, old in enumerate(removed) for j, new in enumerate(added)), reverse=True)
    used_old, used_new, pairs = set(), set(), []
    for score, i, j in scored:
        if score < SAME_COURSE_FIELDS:
            break
        if i not in used_old and j not in used_new:
            used_old.add(i)
            used_new.add(j)
            pairs.append((removed[i], added[j]))
    return sorted(pairs, key=lambda pair: pair[1])


def describe_changes(old_lessons, new_lessons):
    """Readable lines: changed courses (similar rows), added and removed ones."""
    old, new = Counter(map(_row, old_lessons)), Counter(map(_row, new_lessons))
    removed, added = sorted((old - new).elements()), sorted((new - old).elements())
    changed = []
    for row, match in _pairs(removed, added):
        removed.remove(row)
        added.remove(match)
        diffs = [f"{LABELS[name]} «{_day(a)}» → «{_day(b)}»" if name == "weekday"
                 else f"{LABELS[name]} «{a}» → «{b}»"
                 for name, a, b in zip(FIELDS, row, match) if a != b]
        changed.append(f"{_when(match)} · {match[3]}: " + "; ".join(diffs))
    lines = _section("Изменены", changed)
    lines += _section("Новые", ["+ " + _describe(r) for r in added])
    lines += _section("Убраны", ["− " + _describe(r) for r in removed])
    return lines


def compare(live_html, local_html):
    key = content_key(local_html)
    result = Comparison(same=content_key(live_html) == key, key=key,
                        live_stand=stand(live_html), local_stand=stand(local_html))
    if result.same:
        return result
    old, new = lessons(live_html), lessons(local_html)
    if old is None:
        result.lines.append("На сайте нет каталога курсов — сравнить по курсам нельзя.")
        return result
    if new is None:
        return result
    result.lines.append(f"Курсов: {len(old)} → {len(new)}")
    details = describe_changes(old, new)
    result.lines += details or [
        "Курсы и время те же; изменились другие детали страницы (отметки, возраст, оформление)."]
    if old and len(new) < len(old) * DROP_WARNING_SHARE:
        result.warnings.append(
            f"Курсов стало заметно меньше ({len(old)} → {len(new)}). Проверьте файл перед публикацией.")
    return result
