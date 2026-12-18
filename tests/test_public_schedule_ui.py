"""The interactive layer of the schedule HTML: ages, full groups, markup for the script.

Synthetic lessons; the portal is a local HTTP server or a patched fetch, never the network.
The age cases repeat reg_allgemein tests/unit/trial-intake/age-holidays.test.ts: change both.
"""
import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "visualiser"))
import enhanced_export_manager_html as html_export  # noqa: E402
import trial_intake_status  # noqa: E402
from lesson_age import filter_age_ranges, lesson_age_range  # noqa: E402
from lesson_label_utils import lesson_language_note  # noqa: E402

ORIGIN = "https://portal.example.test"
PLANNED = "Der Kurs befindet sich in der Planung"

PORTAL_AGE_CASES = [
    ("Russisch", "3-4JC", (3, 4)),
    ("Tanz", "Tanz Sa 14-18J", (14, 18)),
    ("Ukr. Mus.", "Ukrainische Musik Do 5-6JA", (5, 6)),
    ("Deutsch für Vorschulkinder", "Deutsch 5-6J", (5, 6)),
    ("Tanz", "Tanz Mi ab 7J", (7, None)),
    ("Deutsch", "Deutsch ab 4J Fr", (4, None)),
    ("Logorithmika", "4J Log", (4, 4)),
    ("3Jahrige Ukr", "3J Ukr", (3, 3)),
    ("Russisch", "1B", (5, 6)),
    ("Deutsch", "Deutsch 1Kl Fr", (5, 6)),
    ("Mathe", "4D1", (8, 9)),
    ("Kunst", "Kunst Sa 12E", (16, 17)),
    ("Kunst", "Kunst Fr 6D+8B", (10, 13)),
    ("Kunst", "Kunst Sa 4B+10D", (8, 15)),
    ("Deutsch", "Deutsch Mo ab 9J", (9, None)),
    # A range of classes spans both grades, like joint classes (owner 2026-12-07).
    ("Deutsch", "Deutsch 3-4Kl Mo", (7, 9)),
    ("Schach", "Schach Sa C", (5, None)),
    ("Gitarre", "Gitarre E Di", (10, None)),
    ("Orchester", "Orchester Sa", (6, None)),
    ("English", PLANNED, (6, None)),
    ("Baby", PLANNED + "2", (1, 3)),
    ("1 E", PLANNED + " 1", (5, 6)),
    ("Soroban-Abacus", "Mathe", (6, 9)),
    ("Soroban-Abacus", "Mathe ab 6J", (6, 9)),
    ("Soroban-Abacus", "Mathe ab 10J", (10, None)),
    ("Kunst", "Kunst Mi", (10, None)),
    ("Kunst", "Kunst  Sa", (8, None)),
    ("Kunst", "Kunst Sa StudioO", None),
    ("Russisch", "13A", None),
    ("Musik", PLANNED, None),
    # The subject only where nothing else gives an age (OQ-051).
    ("2 E", PLANNED, (6, 7)),
    ("1 A", PLANNED + " 1", (5, 6)),
    ("12 B", PLANNED, (16, 17)),
    # A range of classes in the subject of a planned card, not only its last grade.
    ("Deutsch 3-4Kl", PLANNED, (7, 9)),
    ("Deutsch 3 - 4 Kl", PLANNED, (7, 9)),
    ("English1", PLANNED + "2", (6, None)),
    ("Baby 2", PLANNED, (1, 3)),
    ("1 E", PLANNED, (5, 6)),
    ("Deutsch 3-4Kl", "Deutsch Mo ab 9J", (9, None)),
    ("3J Di Log", "3J Log", (3, 3)),
    ("Russisch1", "Gruppe", None),
    ("2 Eltern", "Gruppe", None),
]


@pytest.mark.parametrize("subject,group,expected", PORTAL_AGE_CASES)
def test_ages_are_those_of_the_portal(subject, group, expected):
    assert lesson_age_range(subject, group) == expected


@pytest.mark.parametrize("subject,group,expected", [
    ("3Jahrige Di neu", PLANNED + ".", (3, 3)),  # the portal has no age for it
    ("Russisch", "4jährige", (4, 4)),
    ("3Jahrige Ukr", "3J Ukr", (3, 3)),  # a name with an age keeps the portal's answer
])
def test_jahrige_only_fills_a_missing_age(subject, group, expected):
    assert lesson_age_range(subject, group) == expected


def test_the_filter_closes_open_ranges_of_childrens_groups():
    """Owner 2026-11-20: "ab 9J" of a children's group is no course for adults."""
    lessons = [("Mo", "Theater", "Theater ab 11J"), ("Mo", "Theater", "Theater ab 17J"),
               ("Do", "Theater", "Theater ab 7J"), ("Mi", "Tanz", "Tanz Mi ab 7J"),
               ("Mi", "Tanz", "Tanz Mi ab 12J"), ("Sa", "Tanz", "Tanz Sa ab 10J"),
               ("Mo", "Deutsch 3-4Kl", "Deutsch Mo ab 9J"), ("Fr", "Deutsch", "Deutsch ab 4J Fr"),
               ("Sa", "Schach", "Schach Sa C"), ("Mo", "Gitarre", "Gitarre A Mo"), ("Mi", "Kunst", "Kunst Mi"),
               ("Mo", "Soroban-Abacus", "Mathe ab 6J"), ("Sa", "Tanz", "Tanz Sa 14-18J"), ("Di", "Russisch", "3A"),
               ("Sa", "Kunst", "Kunst Sa StudioO"), ("Mo", "Deutsch", "Deutsch ab 16J"),
               ("Mo", "Deutsch 3-4Kl", PLANNED)]
    assert filter_age_ranges(lessons) == {
        ("Mo", "Theater", "Theater ab 11J"): (11, 16),  # below the next group of the day
        ("Mo", "Theater", "Theater ab 17J"): (17, None),  # adults
        ("Do", "Theater", "Theater ab 7J"): (7, 11),
        ("Mi", "Tanz", "Tanz Mi ab 7J"): (7, 11),
        ("Mi", "Tanz", "Tanz Mi ab 12J"): (12, 16),
        ("Sa", "Tanz", "Tanz Sa ab 10J"): (10, 14),
        ("Mo", "Deutsch 3-4Kl", "Deutsch Mo ab 9J"): (9, 9),  # classes 3-4: 7-9 (owner 2026-12-07)
        ("Fr", "Deutsch", "Deutsch ab 4J Fr"): (4, 8),
        ("Sa", "Schach", "Schach Sa C"): (5, 17),
        ("Mo", "Gitarre", "Gitarre A Mo"): (10, 17),
        ("Mi", "Kunst", "Kunst Mi"): (10, 17),
        ("Mo", "Soroban-Abacus", "Mathe ab 6J"): (6, 9),
        ("Sa", "Tanz", "Tanz Sa 14-18J"): (14, 18),
        ("Di", "Russisch", "3A"): (7, 8),
        ("Sa", "Kunst", "Kunst Sa StudioO"): None,
        ("Mo", "Deutsch", "Deutsch ab 16J"): (16, None),
        ("Mo", "Deutsch 3-4Kl", PLANNED): (7, 9),  # the planned card: its subject alone
    }


def lesson(subject, group, start, end, room="2.03"):
    return {"lesson_type": "group", "subject": subject, "group": group, "teacher": "Lehrerin A",
            "room": room, "building": "Villa", "start_time": start, "end_time": end,
            "start_time_mins": int(start[:2]) * 60 + int(start[3:])}


SCHEDULE = {
    "Di": [lesson("Russisch", "3J Russisch", "16:00", "16:45"),
           lesson("3Jahrige Di neu", PLANNED + ".", "16:00", "16:45", "2.09"),
           lesson("Russisch", "3A", "16:50", "18:05")],
    "Sa": [lesson("Kunst", "Kunst Sa StudioO", "13:00", "14:30"),
           lesson("Theater", "Theater ab 7J", "14:35", "15:20")],
}


class Manager(html_export.HtmlExportMixin):
    def __init__(self):
        self.days_of_week = list(SCHEDULE)
        self.schedule_by_day = SCHEDULE
        self.config = None
        self.day_translations = {"Di": "Dienstag", "Sa": "Samstag"}
        self.blocks_per_page = self.max_pages_per_column = 50


def export(tmp_path, portal_answer):
    """The HTML with CTA; portal_answer: the portal's JSON, or an exception it raises."""
    (tmp_path / "config.json").write_text(json.dumps(
        {"trial_intake": {"portal_origin": ORIGIN, "cta_enabled": True}}), encoding="utf-8")
    output = tmp_path / "schedule.html"

    def fetch(origin):
        assert origin == ORIGIN
        if isinstance(portal_answer, Exception):
            raise portal_answer
        return portal_answer

    with patch.object(html_export, "__file__", str(tmp_path / "visualiser" / "enhanced_export_manager_html.py")), \
            patch.object(trial_intake_status, "fetch_catalog", fetch), \
            patch.object(trial_intake_status, "_answers", {}):
        assert Manager().export_to_html(str(output))
    return output.read_text(encoding="utf-8")


def blocks(html):
    """data-group -> markup of its card."""
    return {re.search(r'data-group="([^"]*)"', block)[1]: block.split("\n            </div>")[0]
            for block in html.split('<div class="lesson-block" ')[1:]}


def catalog(html):
    return json.loads(re.search(r'id="trial-intake-catalog">(.*?)</script>', html)[1])


def portal_answer(html, closed_groups):
    """What the portal returns for a published HTML: its catalog and the closed IDs of groups."""
    lessons = catalog(html)["lessons"]
    return {"lessons": lessons, "closedLessonIds": [l["id"] for l in lessons if l["group"] in closed_groups],
            "accepting": True}


def test_a_full_group_gets_the_portal_notice_instead_of_the_button(tmp_path, capsys):
    before = export(tmp_path, OSError("offline"))
    assert "кнопки пробного оставлены у всех групп" in capsys.readouterr().out
    # The office closes "3J Russisch"; by the next export its time has changed: the key survives.
    answer = portal_answer(before, {"3J Russisch"})
    SCHEDULE["Di"][0] = lesson("Russisch", "3J Russisch", "16:10", "16:55")
    try:
        html = export(tmp_path, answer)
    finally:
        SCHEDULE["Di"][0] = lesson("Russisch", "3J Russisch", "16:00", "16:45")
    assert "укомплектованных групп — 1" in capsys.readouterr().out
    cards = blocks(html)
    full = cards["3J Russisch"]
    assert 'data-closed="1"' in full and "trial-intake-link" not in full
    assert ('<div class="trial-intake-closed"><span class="cta-de">Diese Gruppe ist bereits belegt</span>'
            '<span class="cta-ru">Эта группа уже укомплектована</span></div>') in full
    for group in ("3A", PLANNED + ".", "Kunst Sa StudioO"):
        assert "data-closed" not in cards[group] and "trial-intake-link" in cards[group]
    # The portal still finds the full group in the catalog.
    assert "3J Russisch" in {item["group"] for item in catalog(html)["lessons"]}


@pytest.mark.parametrize("answer", [OSError("offline"), {"lessons": "x"}, ["no object"],
                                    {"lessons": [{"id": "a", "subject": 1, "group": "g", "weekday": 2}],
                                     "closedLessonIds": ["a"]}])
def test_without_a_usable_answer_every_card_keeps_its_button(tmp_path, answer):
    cards = blocks(export(tmp_path, answer))
    assert all("trial-intake-link" in card and "data-closed" not in card for card in cards.values())


def test_markup_for_the_script(tmp_path):
    html = export(tmp_path, OSError("offline"))
    cards = blocks(html)
    assert '<html lang="de">' in html and 'id="sp-controls"' in html
    assert "theme-toggle" not in html and "prefers-color-scheme" not in html and "Создано" not in html
    assert '<h1 data-i18n="title">Stundenplan</h1>' in html
    assert '<div class="day-header" data-day="Di">Dienstag</div>' in html
    assert re.search(r'<div class="footer" data-stamp="[0-9.: ]+">Stand: [0-9.: ]+</div>', html)
    assert html.count("<script>") == 1 and "function plural" in html
    planned = cards[PLANNED + "."]
    assert 'data-planned="1"' in planned and 'data-age-min="3" data-age-max="3"' in planned
    assert '<div class="lesson-badge" data-i18n="newBadge">Neue Gruppe</div>' in planned
    assert f'<div class="lesson-group" data-i18n="planned">{PLANNED}.</div>' in planned
    assert 'data-age-min="7" data-age-max="8"' in cards["3A"]
    assert '<span class="lesson-age" data-age-from="7">· ab 7J</span>' in cards["3A"]
    assert "data-age-min" not in cards["Kunst Sa StudioO"] and "data-planned" not in cards["3A"]
    assert all('data-day="' in card for card in cards.values())


def test_theatre_groups_say_that_they_are_in_russian(tmp_path):
    html = export(tmp_path, OSError("offline"))
    cards = blocks(html)
    line = '<div class="lesson-language" data-i18n="inRussian">auf Russisch</div>'
    assert line in cards["Theater ab 7J"]
    # The name of the group is the portal's key and stays as it is.
    assert '<div class="lesson-group">Theater ab 7J</div>' in cards["Theater ab 7J"]
    assert [group for group, card in cards.items() if "lesson-language" in card] == ["Theater ab 7J"]
    assert lesson_language_note({"lesson_type": "group", "subject": "Theater", "group": PLANNED}) == "auf Russisch"
    assert lesson_language_note({"lesson_type": "individual", "subject": "Theater", "group": "A"}) == ""


class _Portal(BaseHTTPRequestHandler):
    status, body = 200, b"{}"

    def do_GET(self):
        self.send_response(self.status)
        if self.status == 302:
            self.send_header("Location", "/elsewhere")
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):
        pass


@pytest.fixture
def portal():
    server = HTTPServer(("127.0.0.1", 0), _Portal)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_fetch_reads_json_and_refuses_redirects_and_oversize(portal):
    server, origin = portal
    _Portal.status, _Portal.body = 200, json.dumps({"lessons": [], "closedLessonIds": []}).encode()
    assert trial_intake_status.fetch_catalog(origin) == {"lessons": [], "closedLessonIds": []}
    _Portal.status = 302
    with pytest.raises(Exception):
        trial_intake_status.fetch_catalog(origin)
    _Portal.status, _Portal.body = 200, b" " * (trial_intake_status.LIMIT + 1)
    with pytest.raises(ValueError):
        trial_intake_status.fetch_catalog(origin)
