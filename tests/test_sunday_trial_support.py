import json
import sys
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from gear_xls import excel_exporter
from gear_xls import rooms_routes


def _regular_block(day="So", lesson_type="individual"):
    return {
        "building": "Villa",
        "day": day,
        "room": "1.01",
        "subject": "Deutsch",
        "teacher": "Teacher",
        "students": "Student",
        "start_time": "10:00",
        "end_time": "11:00",
        "lesson_type": lesson_type,
    }


def test_excel_export_keeps_sunday_trial_row(tmp_path):
    output = tmp_path / "sunday_trial.xlsx"
    row = {
        "subject": "Trial",
        "students": "Student",
        "teacher": "Teacher",
        "room": "1.01",
        "building": "Villa",
        "day": "So",
        "start_time": "10:00",
        "end_time": "11:00",
        "duration": 60,
        "lesson_type": "trial",
        "trial_dates_json": json.dumps(["2026-05-24"]),
    }

    excel_exporter.create_excel_from_html_data([row], str(output))
    ws = load_workbook(output).active

    assert ws.cell(row=2, column=6).value == "So"
    assert ws.cell(row=2, column=10).value == "trial"


def test_excel_export_validation_rejects_non_trial_sunday():
    with pytest.raises(excel_exporter.ExcelExportValidationError) as excinfo:
        excel_exporter.validate_schedule_data_for_export([_regular_block(lesson_type="group")])

    assert excinfo.value.code == "SUNDAY_REGULAR_FORBIDDEN"


def test_rooms_page_exposes_sunday_day_filter():
    js = (PROJECT_ROOT / "gear_xls" / "static" / "rooms_report.js").read_text(encoding="utf-8")

    assert 'id="day-filter-group"' in rooms_routes.ROOMS_PAGE_TEMPLATE
    assert 'id="d-So"' in rooms_routes.ROOMS_PAGE_TEMPLATE
    assert 'label for="d-So">So' in rooms_routes.ROOMS_PAGE_TEMPLATE
    assert '["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]' in js
    assert "ensureDayFilterControls" in js


def test_rooms_page_hides_availability_table_by_default():
    template = rooms_routes.ROOMS_PAGE_TEMPLATE

    assert 'id="btn-toggle-rooms-table"' in template
    assert "{{ t:rooms.table.show }}" in template  # the text of the page language (gear_xls/i18n/rooms.json)
    assert 'id="rooms-navigation-status" hidden' in template
    assert '<div id="rooms-table-wrap" hidden>' in template


def test_rooms_available_results_link_to_schedule_preflight():
    js = (PROJECT_ROOT / "gear_xls" / "static" / "rooms_report.js").read_text(encoding="utf-8")

    assert "available-room-link" in js
    assert "data-building" in js
    assert "data-room" in js
    assert "data-day" in js
    assert "data-start" in js
    assert "data-end" in js
    assert 'params.set("rooms_nav", "1")' in js
    # The free place is shown for viewing: no editing lock is taken on the way.
    assert "navigateToScheduleTarget(readNavigationTarget(button))" in js
    assert "/api/lock" not in js


def test_schedule_loads_rooms_focus_script():
    from gear_xls import editor_page

    focus_js = (PROJECT_ROOT / "gear_xls" / "static" / "rooms_schedule_focus.js").read_text(encoding="utf-8")
    generator = (PROJECT_ROOT / "gear_xls" / "html_javascript.py").read_text(encoding="utf-8")

    assert "static/rooms_schedule_focus.js" in editor_page.PAGE_SCRIPTS
    # The column of the room is shown on the page only, nothing is saved.
    assert "/api/" not in focus_js
    assert "addColumnIfMissing" in focus_js
    assert "toggleDay" in focus_js
    assert "rooms-schedule-focus-cell" in focus_js
    assert "window.gridStart = gridStart" in generator
    assert "window.timeInterval = timeInterval" in generator


def test_rooms_focus_clears_temporary_highlight_on_editor_actions():
    focus_js = (PROJECT_ROOT / "gear_xls" / "static" / "rooms_schedule_focus.js").read_text(encoding="utf-8")

    assert "MutationObserver" in focus_js
    assert "blockMatchesActiveFocus" in focus_js
    assert 'target.closest(".toggle-day-button")' in focus_js
    assert 'event.key === "Escape"' in focus_js
    assert "RoomsScheduleFocus" in focus_js


def test_final_visualiser_filters_sunday_rows():
    from visualiser import data_processor as visualiser_data

    df = pd.DataFrame(
        [
            {"day": "Mo", "subject": "Math", "group": "G1", "teacher": "T", "room": "1.01", "building": "Villa", "start_time": "10:00", "end_time": "11:00", "duration": 60},
            {"day": "So", "subject": "Trial", "group": "S1", "teacher": "T", "room": "1.02", "building": "Villa", "start_time": "10:00", "end_time": "11:00", "duration": 60},
        ]
    )

    days, schedule_by_day = visualiser_data.process_schedule_data(df)

    assert days == ["Mo"]
    assert list(schedule_by_day) == ["Mo"]


def test_final_tv_visualiser_filters_sunday_rows():
    from visualiserTV import data_processor as visualiser_tv_data

    df = pd.DataFrame(
        [
            {"day": "Sa", "subject": "Math", "group": "G1", "teacher": "T", "room": "1.01", "building": "Villa", "start_time": "10:00", "end_time": "11:00", "duration": 60},
            {"day": "So", "subject": "Trial", "group": "S1", "teacher": "T", "room": "1.02", "building": "Villa", "start_time": "10:00", "end_time": "11:00", "duration": 60},
        ]
    )

    days, schedule_by_day = visualiser_tv_data.process_schedule_data(df)

    assert days == ["Sa"]
    assert list(schedule_by_day) == ["Sa"]
