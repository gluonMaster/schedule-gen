"""Managed rental model of the JSON editor layer, restore validation and delivered editor code.

The rental API scenarios run on the database API: tests/test_schedule_api*.py.
"""
import importlib
import json
import sys
from datetime import date
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from gear_xls import backup_manager, restore_manager, state_manager
from gear_xls.generators.html_block_generator import HTMLBlockGenerator


def rental(**updates):
    return {
        "building": "Villa", "day": "Mo", "room": "1.01",
        "subject": "Vermietung", "teacher": "", "students": "Organisation & Kontakt",
        "start_time": "10:00", "end_time": "11:00", "lesson_type": "rental",
        "rental_dates": [], "color": "#abcdef", "notes": "Keep this metadata",
        **updates,
    }


@pytest.fixture
def isolated_individual_file(tmp_path, monkeypatch):
    ind_path = tmp_path / "individual_lessons.json"
    monkeypatch.setattr(state_manager, "INDIVIDUAL_LESSONS_PATH", str(ind_path))
    monkeypatch.setattr(state_manager, "INDIVIDUAL_LOCK_PATH", str(ind_path) + ".lock")
    monkeypatch.setattr(state_manager, "SCHEDULE_HTML_PATH", str(tmp_path / "missing.html"))
    monkeypatch.setattr(state_manager, "_today_local_date", lambda: date(2026, 10, 1))
    return ind_path


@pytest.fixture
def routes(tmp_path, monkeypatch):
    # Import-time logging/secret-key creation also stays outside the working copy.
    for name in ("gear_xls", "xlsx_initial", "visualiser"):
        (tmp_path / name).mkdir()
    (tmp_path / "gui.py").touch()
    (tmp_path / "gear_xls" / "server_routes.py").touch()
    monkeypatch.setenv("SCHEDGEN_PROJECT_ROOT", str(tmp_path))
    module = importlib.import_module("gear_xls.server_routes")
    module.app.config.update(TESTING=True)
    return module


def login(client, role):
    with client.session_transaction() as session:
        session.update(login="operator", display_name="Test", role=role)


@pytest.mark.parametrize("updates,error", [
    ({"rental_dates": ["2026-10-12", "2026-10-05", "2026-10-05"]}, None),
    ({"day": "So", "rental_dates": ["2026-10-04"]}, None),
    ({"day": "So", "rental_dates": []}, "Sunday"),
    ({"rental_dates": "2026-10-05"}, "list"),
    ({"rental_dates": ["2026-02-30"]}, "invalid date"),
    ({"rental_dates": ["2026-10-04"]}, "not matching"),
    ({"rental_dates": ["20261005"]}, "YYYY-MM-DD"),
    ({"start_time": "25:00"}, "invalid"),
    ({"end_time": "09:00"}, "after"),
    ({"teacher": []}, "string"),
])
def test_rental_validation(updates, error):
    block = rental(**updates)
    actual = state_manager._validate_block(block, "organizer")
    assert actual is None if error is None else error in actual
    if error is None:
        assert block["rental_dates"] == sorted(set(updates["rental_dates"]))


def test_rental_and_exact_legacy_trial_are_retained_on_read(isolated_individual_file):
    ind_path = isolated_individual_file
    blocks = [rental(id="dated-rental", rental_dates=["2026-09-28"]),
              rental(id="legacy", lesson_type="trial", subject=" VERMietung ", trial_dates=["2026-09-28"]),
              rental(id="ordinary", lesson_type="trial", subject="Trial", trial_dates=["2026-09-28"])]
    ind_path.write_text(json.dumps({"last_modified": "old", "blocks": blocks}), encoding="utf-8")
    retained = state_manager.get_individual_lessons()["blocks"]
    assert retained == blocks[:2]
    before = ind_path.read_bytes()
    assert state_manager.get_individual_lessons()["blocks"] == retained
    assert ind_path.read_bytes() == before
    ordinary = rental(lesson_type="trial", subject="Trial", trial_dates=["2026-10-05"])
    assert state_manager._validate_block(ordinary, "editor") is None
    assert "rental_dates" not in ordinary
    assert state_manager._validate_block(rental(lesson_type="trial", trial_dates=[]), "editor")


def test_backup_restore_rental_dates_id_and_group_rejection():
    for block in (rental(id="weekly"), rental(id="dated", day="So", rental_dates=["2026-10-04"])):
        data = {"last_modified": "old", "blocks": [block]}
        backup_manager.validate_individual_state(data)
        restored = restore_manager._normalize_individual_state(data, restore_revision="restored")
        assert restored["blocks"] == [block]
        assert restored["last_modified"] == "restored"
    with pytest.raises(backup_manager.BackupValidationError):
        backup_manager.validate_individual_state({"blocks": [rental(id="bad", lesson_type="group")]})
    with pytest.raises(backup_manager.BackupValidationError):
        backup_manager.validate_individual_state({"blocks": [rental(id="bad", day="So")]})


@pytest.mark.parametrize("raw_dates,valid", [('["2026-10-04"]', True), ('[]', False), ('broken', False)])
def test_export_validation_accepts_only_dated_sunday_rental(raw_dates, valid):
    from gear_xls.excel_exporter import ExcelExportValidationError, validate_schedule_data_for_export
    block = rental(day="So", rental_dates_json=raw_dates)
    block.pop("rental_dates")  # Excel payload carries JSON dates, not a conflicting second representation.
    block['duration'] = 60
    if valid:
        validate_schedule_data_for_export([block])
    else:
        with pytest.raises(ExcelExportValidationError):
            validate_schedule_data_for_export([block])


def test_export_accepts_editor_clock_objects(tmp_path):
    # schedule.html sends every row's time as {hour, minute} (block_utils' minutesToTime wins in its closure).
    from openpyxl import load_workbook
    from gear_xls.excel_exporter import create_excel_from_html_data
    clock = lambda hour, minute=0: {"hour": hour, "minute": minute}
    rows = [rental(id="r1", start_time=clock(14, 30), end_time=clock(17, 30), duration=180),
            {"subject": "Kunst", "teacher": "T", "students": "2A", "building": "Villa", "room": "1.02", "day": "Mo",
             "start_time": clock(10), "end_time": clock(11), "duration": 60, "lesson_type": "group", "color": "#fff"}]
    path = create_excel_from_html_data(rows, str(tmp_path / "export.xlsx"))
    values = [[cell.value for cell in row] for row in load_workbook(path)["Schedule"].iter_rows(min_row=2)]
    assert [row[6:9] for row in values] == [["14:30", "17:30", 180], ["10:00", "11:00", 60]]
    assert (values[0][9], values[0][11]) == ("rental", "r1")


@pytest.mark.parametrize("teacher,students", [("", "Org"), ("Contact", ""), ("", "")])
def test_generated_block_preserves_empty_positions_dates_and_id(teacher, students):
    interval = rental(id="stable-id", teacher=teacher, students=students, rental_dates=["2026-10-05"])
    interval.update(start=600, end=660, col=0)
    html = HTMLBlockGenerator()._generate_single_block(interval, 0, 540)
    assert "data-block-id='stable-id'" in html
    assert "data-source-layer='individual'" in html
    attrs, body = html.split(">", 1)
    parsed = state_manager._parse_embedded_individual_block(attrs, body.rsplit("</div>", 1)[0])
    assert parsed["id"] == "stable-id" and parsed["lesson_type"] == "rental"
    assert (parsed["teacher"], parsed["students"], parsed["room"]) == (teacher, students, "1.01")
    assert parsed["rental_dates"] == ["2026-10-05"]


def test_generator_and_route_deliver_updated_editor_code(routes, tmp_path, monkeypatch):
    from gear_xls.html_javascript import get_javascript
    js = get_javascript(15, 100, 45, ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"], 5)
    for name in ("block_creation_dialog", "editing_update", "lesson_type_filter", "export_to_excel", "block_content_sync", "conflict_detector"):
        assert (PROJECT_ROOT / "gear_xls" / "js_modules" / f"{name}.js").read_text(encoding="utf-8") in js
    html_path = tmp_path / "test-schedule.html"
    html_path.write_text("<html><head></head><body></body></html>", encoding="utf-8")
    monkeypatch.setattr(routes, "get_schedule_html_path", lambda: str(html_path))
    monkeypatch.setattr(routes, "get_static_dir", lambda: str(PROJECT_ROOT / "gear_xls" / "static"))
    monkeypatch.setattr(routes, "get_js_modules_dir", lambda: str(PROJECT_ROOT / "gear_xls" / "js_modules"))
    with routes.app.test_client() as client:
        login(client, "organizer")
        html = client.get("/schedule").get_data(as_text=True)
        for url, file in [
            ("/static/individual_ui.js", "static/individual_ui.js"),
            ("/static/base_sync_ui.js", "static/base_sync_ui.js"),
            ("/static/auth_ui.js", "static/auth_ui.js"),
            ("/js_modules/trial_ui.js", "js_modules/trial_ui.js"),
            ("/js_modules/conflict_detector.js", "js_modules/conflict_detector.js"),
            ("/static/lock_ui.js", "static/lock_ui.js"),
        ]:
            version = {"conflict_detector": "20261001_rental6", "base_sync_ui": "20261001_rental4",
                       "lock_ui": "20261001_rental4", "auth_ui": "20261002_editor1",
                       "individual_ui": "20261002_editor1"}.get(url.rsplit("/", 1)[1][:-3], "20261002_rental7")
            assert f'{url}?v={version}' in html
            response = client.get(url + "?v=" + version)
            assert response.status_code == 200
            assert response.data == (PROJECT_ROOT / "gear_xls" / file).read_bytes()
