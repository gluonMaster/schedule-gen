"""Excel as a tool on the database: the export (/export_to_excel, button 7.0), the loading
of an optimization result (button 3) and «Новое расписание»."""
import inspect
import json
import os
import shutil
from pathlib import Path

import openpyxl
import pytest

from conftest import lesson
from former_path import optimize_schedule_workbook
from gear_xls import excel_db_export, excel_db_import, excel_exporter, excel_parser, group_replacement
from gear_xls.schedule_exchange import read_sync_metadata
from modul1_boundary import write_planning_boundary

PARITY_DB_ENV = "SCHEDGEN_PARITY_DB"
ESSENTIAL = ("lesson_type", "building", "day", "room", "start_time", "end_time", "subject", "teacher", "students",
             "color", "trial_dates", "rental_dates", "metadata")
FIXTURE = [
    lesson("group", room="K.07", subject="Mathe", teacher="Lehrer A", students="2A", end_time="10:45"),
    lesson("group", day="Di", room="2.05", subject="Kunst", teacher="Lehrer B", students="3B", color="#55fac2",
           start_time="16:00", end_time="17:30", metadata={"note": "Raum tauschen"}),
    lesson("group", building="Kolibri", day="Mi", room="0.3", subject="Schach", teacher="Lehrer C",
           students="Schach 1", color="#77ddff", start_time="15:00", end_time="16:00"),
    lesson("group", day="Sa", room="1.03", subject="Russisch", teacher="Lehrer D", students="1A, 1B",
           start_time="09:15", end_time="10:00"),
    lesson("individual", day="Mi", room="2.04", teacher="Lehrer A", start_time="14:30", end_time="15:15",
           metadata={"notes": "keep me"}),
    lesson("nachhilfe", building="Kolibri", day="Fr", room="2.1", start_time="15:00", end_time="16:00"),
    lesson("trial", day="Do", room="1.05", trial_dates=["2027-01-07"], start_time="17:00", end_time="17:45"),
    lesson("rental", building="Kolibri", room="0.01", start_time="19:00", end_time="21:00"),
    lesson("rental", day="Sa", room="K.08", rental_dates=["2027-01-02"], start_time="10:30", end_time="11:00"),
]


@pytest.fixture
def api(schedule_api):
    for item in FIXTURE:
        schedule_api.seed(item)
    return schedule_api


def essential(record):
    return tuple(json.dumps(record.get(key), sort_keys=True) for key in ESSENTIAL)


def by_type(state, managed):
    return [item for item in state["lessons"] if (item["lesson_type"] != "group") == managed]


def last_seq(api, managed):
    return max(row["seq"] for row in api.journal() if (row["lesson_type"] != "group") == managed)


def load(path, **kwargs):
    logs = []
    outcome = excel_db_import.load_workbook(str(path), author="admin_one", log=logs.append, **kwargs)
    return outcome, logs


def safety_backups(api):
    directory = Path(api.db_path).parents[1] / "backups"
    return sorted(directory.glob("*.zip")) if directory.is_dir() else []


def set_sync_value(path, key, value):
    book = openpyxl.load_workbook(path)
    for row in book["__schedule_sync"].iter_rows(min_row=2):
        if row[0].value == key:
            row[1].value = value
    book.save(path)
    book.close()


def sheet(path, name):
    book = openpyxl.load_workbook(path)
    rows = [[cell.value for cell in row] for row in book[name].iter_rows()]
    state = book[name].sheet_state
    book.close()
    return rows, state


# --- Export ----------------------------------------------------------------------------

def former_browser_row(item):
    """The row collectScheduleData of the removed js_modules/export_to_excel.js sent for a block."""
    managed = item["lesson_type"] != "group"
    hours = [int(part) for clock in (item["start_time"], item["end_time"]) for part in clock.split(":")]
    return {
        "subject": item["subject"], "students": item["students"], "teacher": item["teacher"],
        "room": item["room"], "room_display": item["room"], "building": item["building"], "day": item["day"],
        "start_time": item["start_time"], "end_time": item["end_time"],
        "duration": hours[2] * 60 + hours[3] - hours[0] * 60 - hours[1],
        "color": item["color"], "lesson_type": item["lesson_type"],
        "trial_dates_json": json.dumps(item["trial_dates"]) if item["lesson_type"] == "trial" else "",
        "rental_dates_json": json.dumps(item["rental_dates"]) if item["lesson_type"] == "rental" else "",
        "block_id": item["id"] if managed else "",
        "source_layer": "individual" if managed else "base",
        "block_metadata_json": json.dumps(item["metadata"]),
    }


def test_export_is_the_workbook_of_the_former_web_export(api, tmp_path):
    export = excel_db_export.export_workbook(author="admin_one")
    state = api.state()
    assert Path(export.path).parent == Path(api.db_path).parents[1] / "excel_exports"
    assert Path(export.path).name.startswith("schedule_export_") and export.lessons == len(FIXTURE)
    assert export.sync_metadata == {
        "format_version": 1, "source_base_revision": f"db:1:{last_seq(api, managed=False)}",
        "source_individual_revision": f"db:1:{last_seq(api, managed=True)}", "snapshot_scope": "full"}

    reference = tmp_path / "former.xlsx"
    excel_exporter.create_excel_from_html_data([former_browser_row(item) for item in state["lessons"]],
                                               str(reference), sync_metadata=export.sync_metadata)
    new_rows, _ = sheet(export.path, "Schedule")
    old_rows, _ = sheet(reference, "Schedule")
    assert new_rows[0] == old_rows[0] and new_rows[0][:11][-2:] == ["Тип занятия", "Даты (JSON)"]
    assert sorted(map(repr, new_rows[1:])) == sorted(map(repr, old_rows[1:]))  # the page had its own order
    assert sheet(export.path, "__schedule_sync") == sheet(reference, "__schedule_sync")
    assert sheet(export.path, "__schedule_sync")[1] == "veryHidden"

    # The parser reads the export back into the same lessons; Villa K.07 stays a Villa room.
    rows = excel_parser.parse_schedule(export.path)
    assert rows.sync_metadata == export.sync_metadata
    assert sorted(essential(excel_db_import.file_lesson(row)) for row in rows.values()) == sorted(
        essential(item) for item in state["lessons"])


def test_export_route_gives_the_server_workbook_to_the_admin_only(api):
    response = api.client("admin_one", "admin").post("/export_to_excel")
    assert response.status_code == 200
    assert response.mimetype == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    disposition = response.headers["Content-Disposition"]
    assert disposition.startswith("attachment") and "schedule_export_" in disposition
    path = Path(api.db_path).parents[1] / "excel_exports" / disposition.split("=")[-1]
    assert path.read_bytes() == response.data
    response.close()
    for role in ("editor", "organizer", "viewer"):
        assert api.client(f"{role}_one", role).post("/export_to_excel").status_code == 403


def test_export_of_an_empty_database_is_refused(schedule_api):
    response = schedule_api.client("admin_one", "admin").post("/export_to_excel")
    assert response.status_code == 400 and response.json["code"] == "EXPORT_FAILED"


# --- Loading (button 3) ------------------------------------------------------------------

def test_round_trip_through_the_optimizer_replaces_group_lessons(api, tmp_path):
    before = api.state()
    export = excel_db_export.export_workbook(author="admin_one")
    optimized = optimize_schedule_workbook(export.path, tmp_path)

    outcome, logs = load(optimized)
    assert outcome.ok and outcome.warnings == [], outcome.message
    after = api.state()
    # Group lessons are those of the database (new ids are fine), managed ones are untouched.
    assert sorted(map(essential, by_type(after, False))) == sorted(map(essential, by_type(before, False)))
    assert not {item["id"] for item in by_type(after, False)} & {item["id"] for item in by_type(before, False)}
    assert by_type(after, True) == by_type(before, True)
    assert after["epoch"] == 2 and after["columns"] == before["columns"]
    row = api.journal()[-1]
    assert (row["action"], row["entity"], row["entity_id"], row["author"]) == (
        "replace", "dataset", "optimizer_result", "admin_one")
    safety = json.loads(row["after_json"])["safety_backup_id"]
    assert [path.stem for path in safety_backups(api)] == [safety] and safety in outcome.message
    assert "Загружено групповых занятий: 4 (было 4)" in outcome.message

    # The same result cannot be applied twice: the epoch of the export is gone.
    outcome, logs = load(optimized)
    assert not outcome.ok and "изменились после экспорта" in outcome.message


def test_project_bookings_go_out_as_fixed_rentals_and_come_back_without_differences(api, tmp_path):
    weekly = api.seed(lesson("project", room="0.06", day="Di", start_time="12:00", end_time="15:00",
                             comment="intern", metadata={"note": "Schlüssel"}))
    dated = api.seed(lesson("project", project="sozialpaedagogik", subject="Elternabend", day="Do", room="1.03",
                            teacher="", students="", rental_dates=["2026-10-08"], start_time="18:00",
                            end_time="19:30"))
    export = excel_db_export.export_workbook(author="admin_one")
    rows = {row["block_id"]: row for row in excel_parser.parse_schedule(export.path).values()}
    for booking in (weekly, dated):
        row = rows[booking["id"]]
        assert (row["lesson_type"], row["rental_dates"]) == ("rental", booking["rental_dates"])
        assert row["block_metadata"] == dict(booking["metadata"], project=booking["project"])
        # Read back, the row is the booking again (the comment stays in the database only).
        back = excel_db_import.file_lesson(row)
        assert essential(back) == essential(booking) and back["project"] == booking["project"]

    # The Python equivalent of Modul1 gives the optimizer fixed room bookings, like rentals.
    planning = tmp_path / "newpref.xlsx"
    write_planning_boundary(export.path, planning)
    from reader import ScheduleReader
    classes = {item.block_id: item for item in ScheduleReader(str(planning)).read_excel()}
    for booking in (weekly, dated):
        item = classes[booking["id"]]
        assert item.is_rental and item.fixed_start_time and item.resource_teacher == ""
        assert item.possible_rooms == ["V" + booking["room"]] and item.rental_dates == booking["rental_dates"]

    # The solver keeps them in place; button 3 reports no difference and leaves them unchanged.
    optimized = optimize_schedule_workbook(export.path, tmp_path)
    solved = {row["block_id"]: row for row in excel_parser.parse_schedule(optimized).values()}
    assert {key: solved[dated["id"]][key] for key in ("lesson_type", "day", "start_time", "end_time", "rental_dates",
                                                      "block_metadata")} == {
        "lesson_type": "rental", "day": "Do", "start_time": "18:00", "end_time": "19:30",
        "rental_dates": ["2026-10-08"], "block_metadata": {"project": "sozialpaedagogik"}}
    before = by_type(api.state(), True)
    outcome, logs = load(optimized)
    assert outcome.ok and outcome.warnings == [], outcome.message
    assert by_type(api.state(), True) == before


def test_button_3_reports_a_changed_booking_as_a_booking(api):
    booking = api.seed(lesson("project", room="0.06", day="Di", start_time="12:00", end_time="15:00"))
    export = excel_db_export.export_workbook(author="admin_one")
    with api.conn() as conn:
        assert api.repository.update_lesson(conn, booking["id"], {"project": "mit-respekt", "start_time": "12:30"},
                                            expected_version=1, author="editor_one", epoch=1).ok
    outcome, logs = load(export.path)
    assert outcome.ok and outcome.details == [
        "в файле иначе: «Frauentreff» Di 12:30–15:00, Villa 0.06 — начало 12:30 → 12:00; проект mit-respekt → frauentreff"]


@pytest.mark.skipif(not os.environ.get(PARITY_DB_ENV), reason=f"{PARITY_DB_ENV}: path to a closed database copy")
def test_round_trip_on_database_copy(schedule_api, tmp_path):
    """Run with SCHEDGEN_PARITY_DB=<closed schedgen.sqlite3, e.g. migrated from current data>."""
    shutil.copy2(os.environ[PARITY_DB_ENV], schedule_api.db_path)  # opening migrates the schema: only the copy
    export = excel_db_export.export_workbook(author="round_trip")
    before = schedule_api.state()  # after the trial cleanup of the export
    outcome, logs = load(optimize_schedule_workbook(export.path, tmp_path))
    assert outcome.ok, outcome.message
    after = schedule_api.state()
    assert sorted(map(essential, by_type(after, False))) == sorted(map(essential, by_type(before, False)))
    assert by_type(after, True) == by_type(before, True)
    print(f"round trip: {len(by_type(after, False))} group, {len(by_type(after, True))} managed lessons; "
          f"warnings: {outcome.warnings}")


def test_group_change_after_the_export_refuses_the_load(api):
    export = excel_db_export.export_workbook(author="admin_one")
    group = by_type(api.state(), False)[0]
    with api.conn() as conn:
        assert api.repository.update_lesson(conn, group["id"], {"teacher": "Neu"}, expected_version=1,
                                            author="admin_one", epoch=1).ok
    before = api.state()
    outcome, logs = load(export.path)
    assert not outcome.ok and outcome.message.startswith("Групповые занятия изменились после экспорта, сделайте новый")
    assert api.state() == before and safety_backups(api) == []


def test_managed_change_after_the_export_does_not_stop_the_load(api):
    export = excel_db_export.export_workbook(author="admin_one")
    individual = next(item for item in api.state()["lessons"] if item["lesson_type"] == "individual")
    with api.conn() as conn:
        assert api.repository.update_lesson(conn, individual["id"], {"teacher": "Neu"}, expected_version=1,
                                            author="editor_one", epoch=1).ok
    outcome, logs = load(export.path)
    assert outcome.ok
    # The database stays the source of managed lessons; the difference is reported.
    stored = next(item for item in api.state()["lessons"] if item["id"] == individual["id"])
    assert stored["teacher"] == "Neu" and stored["version"] == 2
    assert outcome.details == [f"в файле иначе: «Ind. Mathe» Mi 14:30–15:15, Villa 2.04 — преподаватель Neu → Lehrer A"]
    assert outcome.warnings and "расходятся с базой (1)" in outcome.message


def test_workbook_without_provenance_only_into_an_empty_group_layer(api, tmp_path):
    state = api.state()
    groups = [excel_db_export.export_row(item) for item in by_type(state, False)]
    stray = dict(excel_db_export.export_row(by_type(state, True)[0]), block_id="", source_layer="")
    fresh = tmp_path / "optimized_schedule.xlsx"  # like a fresh optimization of schedule_planning
    excel_exporter.create_excel_from_html_data(groups + [stray], str(fresh))
    outcome, logs = load(fresh)
    assert not outcome.ok and "только в пустое расписание" in outcome.message and "групповых занятий: 4" in outcome.message
    assert api.state() == state

    answer = group_replacement.new_schedule("admin_one", "Admin_One")
    emptied = api.state()
    assert answer["removed_group_lessons"] == 4 and not by_type(emptied, False)
    assert by_type(emptied, True) == by_type(state, True) and emptied["epoch"] == 2
    assert len(emptied["columns"]) == (16 + 7) * 7
    assert {"building": "Kolibri", "day": "So", "room": "2.7"} in emptied["columns"]

    outcome, logs = load(fresh)
    assert outcome.ok, outcome.message
    assert sorted(map(essential, by_type(api.state(), False))) == sorted(map(essential, by_type(state, False)))
    assert any(line.startswith("в базе нет: «Ind. Mathe»") for line in outcome.details)
    assert len(safety_backups(api)) == 2


def test_partial_snapshot_is_refused(api):
    export = excel_db_export.export_workbook(author="admin_one")
    set_sync_value(export.path, "snapshot_scope", "partial")
    before = api.state()
    outcome, logs = load(export.path)
    assert not outcome.ok and "partial" in outcome.message and api.state() == before


def test_group_row_against_the_rules_refuses_the_load(api):
    export = excel_db_export.export_workbook(author="admin_one")
    book = openpyxl.load_workbook(export.path)
    first_group = next(row for row in book["Schedule"].iter_rows(min_row=2) if row[9].value == "group")
    first_group[5].value = "So"
    book.save(export.path)
    book.close()
    before = api.state()
    outcome, logs = load(export.path)
    assert not outcome.ok and "не проходят проверку (1)" in outcome.message
    assert "В воскресенье возможны только пробные занятия, аренда и брони проектов." in outcome.details[0]
    assert api.state() == before and safety_backups(api) == []


# --- Epoch and «Новое расписание» ------------------------------------------------------------

def test_load_and_new_schedule_raise_the_epoch_for_open_pages(api):
    admin = api.client("admin_one", "admin")
    editor = api.client("editor_one", "editor")
    version = api.state()["data_version"]
    assert editor.get(f"/api/changes?since={version}&epoch=1").json["reload_required"] is False

    export = excel_db_export.export_workbook(author="admin_one")
    assert load(export.path)[0].ok
    feed = editor.get(f"/api/changes?since={version}&epoch=1").json
    assert feed["reload_required"] is True and feed["epoch"] == 2
    individual = next(item for item in api.state()["lessons"] if item["lesson_type"] == "individual")
    response = editor.patch(f"/api/lessons/{individual['id']}",
                            json={"epoch": 1, "expected_version": 1, "changes": {"teacher": "X"}})
    assert response.status_code == 409 and response.json["code"] == "EPOCH_CHANGED"

    assert editor.post("/api/schedule/new", json={"confirm": True}).status_code == 403
    assert admin.post("/api/schedule/new", json={}).json["code"] == "CONFIRM_REQUIRED"
    answer = admin.post("/api/schedule/new", json={"confirm": True}).json
    assert answer["ok"] and answer["epoch"] == 3 and answer["removed_group_lessons"] == 4
    assert answer["safety_backup"]["download_url"] == f"/api/backups/{answer['safety_backup']['id']}/download"
    version = api.state()["data_version"]
    assert editor.get(f"/api/changes?since={version}&epoch=2").json["reload_required"] is True
    assert api.journal()[-1]["entity_id"] == "new_schedule"


# --- Button 7.0 without Excel --------------------------------------------------------------------

class FakeExcelSteps:
    """The Excel steps of AppActions without Excel: the macro writes Plannung as Modul1 does."""

    def __init__(self, root, convert_ok=True):
        self.root, self.convert_ok, self.calls, self.logs = root, convert_ok, [], []

    def log_action(self, message):
        self.logs.append(message)

    def get_program_directory(self):
        return str(self.root)

    def _check_directory(self):
        return True

    def _convert_xlsx_to_xlsm_with_macro(self, xlsx_file):
        self.calls.append(("convert", xlsx_file))
        return xlsx_file[:-5] + ".xlsm" if self.convert_ok else None

    def _run_excel_macro(self, xlsm_file, macro_name="CreateSchedulePlanning"):
        self.calls.append(("macro", xlsm_file))
        write_planning_boundary(self.calls[0][1], self.root / "xlsx_initial" / "newpref.xlsx")
        return True


def test_button_7_0_passes_a_fresh_export_to_the_former_excel_steps(api):
    from gui_services.app_actions import AppActions
    from gui_services.preference_actions import PreferenceActions

    # The fake has the signatures of the unchanged AppActions steps.
    for name in ("_convert_xlsx_to_xlsm_with_macro", "_run_excel_macro"):
        assert inspect.signature(getattr(AppActions, name)) == inspect.signature(getattr(FakeExcelSteps, name))
    root = Path(api.db_path).parents[2]
    newpref = root / "xlsx_initial" / "newpref.xlsx"
    newpref.write_text("stale", encoding="utf-8")
    os.utime(newpref, (0, 0))
    app = FakeExcelSteps(root)
    path, error = PreferenceActions(app).build_newpref()
    assert error is None and path == str(newpref)
    (convert, exported), (macro, xlsm) = app.calls
    assert (convert, macro) == ("convert", "macro") and xlsm == exported[:-5] + ".xlsm"
    assert Path(exported).parent == root / "gear_xls" / "excel_exports"
    book = openpyxl.load_workbook(newpref)
    assert read_sync_metadata(book)["source_base_revision"] == f"db:1:{last_seq(api, managed=False)}"
    book.close()
    assert len(sheet(exported, "Schedule")[0]) == len(FIXTURE) + 1

    # A failed conversion stops before the macro.
    app = FakeExcelSteps(root, convert_ok=False)
    assert PreferenceActions(app).build_newpref() == (None, "Не удалось конвертировать файл в .xlsm")
    assert [step for step, _ in app.calls] == ["convert"]
