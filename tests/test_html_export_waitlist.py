"""Planned cards of the public HTML lead to the portal's waitlist (portal WL-01, WL-02).

Synthetic lessons only: no Office, GUI, Flask or network. The project config.json stays
untouched: the exporter reads its settings next to its own __file__, patched to tmp_path.
"""
import json
import re
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "visualiser"))
import enhanced_export_manager_html as html_export  # noqa: E402
import trial_intake_status  # noqa: E402
from planned_lessons import is_planned_group, planned_display_group  # noqa: E402

ORIGIN = "https://portal.example.test"
PLANNED = "Der Kurs befindet sich in der Planung"

# Copy of reg_allgemein/tests/fixtures/trial-intake/planned-groups.json, the examples the portal
# tests its own rule on. Change both lists together.
PORTAL_PLANNED_GROUPS = [
    ("Der Kurs befindet sich in der Planung", True),
    ("Der Kurs befindet sich in der Planung 1", True),
    ("Der Kurs befindet sich in der Planung2", True),
    ("  Der   Kurs befindet  sich in der\tPlanung  ", True),
    ("DER KURS BEFINDET SICH IN DER PLANUNG 3", True),
    ("der kurs befindet sich in der planung", True),
    ("Der Kurs befindet sich in der Planung Übung", True),
    ("Kunst Di 3A", False),
    ("Planung", False),
    ("Der Kurs befindet sich", False),
    ("Kurs in Planung", False),
    ("Deutsch Mo ab 9J", False),
    ("Der Kurs befindet sich in der Plan", False),
]


def lesson(subject, group, start, end, building="Kolibri"):
    return {"lesson_type": "group", "subject": subject, "group": group, "teacher": "Lehrerin A",
            "room": "0.07", "building": building, "start_time": start, "end_time": end,
            "start_time_mins": int(start[:2]) * 60 + int(start[3:])}


SCHEDULE = {
    "Di": [lesson("English", PLANNED, "16:00", "17:00"),
           lesson("1 E", PLANNED + " 1", "16:00", "16:45", "Villa"),
           lesson("Kunst", "Kunst Di 3A", "15:00", "16:00")],
    "Do": [lesson("Baby", PLANNED + "2", "16:00", "16:45")],
}


class Manager(html_export.HtmlExportMixin):
    def __init__(self):
        self.days_of_week = list(SCHEDULE)
        self.schedule_by_day = SCHEDULE
        self.config = None
        self.day_translations = {"Di": "Dienstag", "Do": "Donnerstag"}
        self.blocks_per_page = self.max_pages_per_column = 50


@pytest.fixture(autouse=True)
def offline_portal(monkeypatch):
    """No network: the portal does not answer, so every card keeps its button."""
    def refuse(origin):
        raise OSError("offline test")
    monkeypatch.setattr(trial_intake_status, "fetch_catalog", refuse)
    monkeypatch.setattr(trial_intake_status, "_answers", {})


def export(tmp_path, cta_enabled):
    (tmp_path / "config.json").write_text(json.dumps(
        {"trial_intake": {"portal_origin": ORIGIN, "cta_enabled": cta_enabled}}), encoding="utf-8")
    output = tmp_path / "schedule.html"
    with patch.object(html_export, "__file__", str(tmp_path / "visualiser" / "enhanced_export_manager_html.py")):
        assert Manager().export_to_html(str(output))
    return output.read_text(encoding="utf-8")


def cards(html):
    """lesson id -> (data-group, shown group, link markup or None) of every rendered card."""
    result = {}
    for block in html.split('<div class="lesson-block" ')[1:]:
        block = block.split("\n            </div>")[0]
        link = re.search(r'<a class="trial-intake-link".*</a>', block)
        result[re.search(r'data-lesson-id="([0-9a-f]{64})"', block)[1]] = (
            re.search(r'data-group="([^"]*)"', block)[1],
            re.search(r'<div class="lesson-group"[^>]*>([^<]*?) ?(?:<span|</div>)', block)[1],
            link[0] if link else None)
    return result


def catalog(html):
    match = re.search(r'<script type="application/json" id="trial-intake-catalog">(.*?)</script>', html)
    return json.loads(match[1])


def expected_models():
    """catalog_lesson of the source rows, in the exporter's order: day, then start time."""
    return [html_export.catalog_lesson(item, day) for day, items in SCHEDULE.items()
            for item in sorted(items, key=lambda row: row["start_time_mins"])]


@pytest.mark.parametrize("group,planned", PORTAL_PLANNED_GROUPS)
def test_planned_rule_matches_the_portal_examples(group, planned):
    assert is_planned_group(group) is planned


@pytest.mark.parametrize("group,shown", [
    (PLANNED, PLANNED), (PLANNED + " 1", PLANNED), (PLANNED + "2", PLANNED),
    ("  Der   Kurs befindet  sich in der\tPlanung  ", PLANNED), ("DER KURS BEFINDET SICH IN DER PLANUNG 3", PLANNED),
    (PLANNED + " Übung", PLANNED + " Übung"), ("Kunst Di 3A", "Kunst Di 3A"),
])
def test_display_group_drops_only_the_numeric_suffix(group, shown):
    assert planned_display_group(group) == shown


def test_planned_cards_link_to_the_waitlist_and_keep_their_ids(tmp_path):
    html = export(tmp_path, cta_enabled=True)
    models = expected_models()
    rendered = cards(html)
    assert set(rendered) == {model["id"] for model in models}
    for model in models:
        data_group, shown, link = rendered[model["id"]]
        assert data_group == model["group"]  # filter attribute and ID stay from the source group
        if is_planned_group(model["group"]):
            assert shown == PLANNED
            assert link == (f'<a class="trial-intake-link" href="{ORIGIN}/warteliste?lesson={model["id"]}">'
                            '<span class="cta-de">Auf die Warteliste</span><span class="cta-ru">В лист ожидания</span></a>')
        else:
            assert shown == model["group"]
            assert link == (f'<a class="trial-intake-link" href="{ORIGIN}/probestunde?lesson={model["id"]}">'
                            '<span class="cta-de">Probestunde anfragen</span><span class="cta-ru">Запросить пробное</span></a>')
    assert sum(is_planned_group(model["group"]) for model in models) == 3
    assert catalog(html) == {"version": 1, "lessons": models}


def test_disabled_cta_renders_no_links(tmp_path):
    html = export(tmp_path, cta_enabled=False)
    assert "trial-intake-link\" href" not in html and "/warteliste" not in html and "/probestunde" not in html
    assert all(link is None for _, _, link in cards(html).values())
    assert catalog(html) == {"version": 1, "lessons": expected_models()}
