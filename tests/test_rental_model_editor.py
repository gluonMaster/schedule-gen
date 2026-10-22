"""Rental rows of the Excel export and rental blocks of the former generated page.

The rental rules and API scenarios run on the database API: tests/test_schedule_api*.py;
backups and restore: tests/test_backups.py; the editor page: tests/test_schedule_page.py.
"""
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from gear_xls.html_block_parser import parse_activity_block


def rental(**updates):
    return {
        "building": "Villa", "day": "Mo", "room": "1.01",
        "subject": "Vermietung", "teacher": "", "students": "Organisation & Kontakt",
        "start_time": "10:00", "end_time": "11:00", "lesson_type": "rental",
        "rental_dates": [], "color": "#abcdef", "notes": "Keep this metadata",
        **updates,
    }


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


# A rental block as the former generator (HTMLBlockGenerator, removed in phase 07) wrote it into
# schedule.html; the migration still reads such pages. {lines}: the teacher and students lines.
LEGACY_RENTAL_BLOCK = (
    "<div class='activity-block activity-day-Mo lesson-type-rental' data-day='Mo' data-col-index='0' "
    "data-building='Villa' data-room='1.01' data-lesson-type='rental'  data-rental-dates='[&quot;2026-10-05&quot;]'  "
    "data-source-layer='individual' data-block-id='stable-id' data-block-metadata='{{}}' data-start-time='10:00' "
    "data-end-time='11:00' data-start-row='12' data-row-span='12' style='top:231.0px; left:80px; width:100px; "
    "height:182.75px; background-color:#abcdef; color:#000000; text-shadow:0 0 1px rgba(255, 255, 255, 0.5);'>"
    "<strong>Vermietung</strong>{lines}<br>1.01<br>10:00-11:00<br>&#128197; 05.10.2026</div>"
)


@pytest.mark.parametrize("teacher,students", [("", "Org"), ("Contact", ""), ("", "")])
def test_generated_block_preserves_empty_positions_dates_and_id(teacher, students):
    html = LEGACY_RENTAL_BLOCK.format(lines=f"<br>{teacher}<br>{students}")
    assert "data-block-id='stable-id'" in html
    assert "data-source-layer='individual'" in html
    attrs, body = html.split(">", 1)
    parsed = parse_activity_block(attrs, body.rsplit("</div>", 1)[0])
    assert parsed["id"] == "stable-id" and parsed["lesson_type"] == "rental"
    assert (parsed["teacher"], parsed["students"], parsed["room"]) == (teacher, students, "1.01")
    assert parsed["rental_dates"] == ["2026-10-05"]
