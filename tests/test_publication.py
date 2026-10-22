"""Publication from the database (buttons 4, 7, 8): checks, files, mark and parity with the old path."""
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import pytest

from conftest import API_TODAY, lesson
from gear_xls import excel_exporter, publication
from gear_xls.storage import repository
from gear_xls.storage.db import get_meta, open_db
from modul1_boundary import write_planning_boundary

ROOT = Path(__file__).resolve().parents[1]
MAIN_OUTPUTS = publication.OUTPUTS["visualiser"]
SYNC = dict(format_version=1, source_base_revision='', source_individual_revision='', snapshot_scope='full')
SOLVER_LIMIT_SECONDS = 5  # as in the existing solver tests
FOOTER = re.compile(r'Создано: \d\d\.\d\d\.\d{4} \d\d:\d\d')
PARITY_DB_ENV = "SCHEDGEN_PARITY_DB"


def project(api, destination=None):
    root = Path(api.db_path).parents[2]
    (root / "visualiserTV").mkdir(exist_ok=True)
    config = {"auto_copy_enabled": destination is not None, "copy_destination_path": str(destination or "")}
    (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
    return root


class FakeVisualiser:
    """run_command that checks the snapshot input and writes new outputs."""

    def __init__(self, returncode=0):
        self.calls = []
        self.returncode = returncode

    def __call__(self, argv, cwd):
        self.calls.append((argv, cwd))
        data = json.loads((Path(cwd) / argv[argv.index("--input-json") + 1]).read_text(encoding="utf-8"))
        assert data["format"] == publication.SNAPSHOT_FORMAT
        for name in publication.OUTPUTS[Path(cwd).name]:
            path = Path(cwd) / name
            path.write_text(f"new {len(data['records'])}", encoding="utf-8")
            # A fresh mtime even within one tick of the clock (run() compares mtimes).
            stamp = time.time_ns() + len(self.calls) * 10 ** 9
            os.utime(path, ns=(stamp, stamp))
        return self.returncode


def run(api, mode, runner, **kwargs):
    logs = []
    outcome = publication.run(mode, author="admin_one", project_root=str(project_root(api)), run_command=runner,
                              log=logs.append, today=API_TODAY, **kwargs)
    return outcome, logs


def project_root(api):
    return Path(api.db_path).parents[2]


def mark(api):
    with api.conn() as conn:
        return get_meta(conn, repository.LAST_PUBLICATION)


def previous_outputs(root, destination):
    for directory in (root / "visualiser", destination):
        for name in MAIN_OUTPUTS:
            (directory / name).write_text("previous", encoding="utf-8")


def file_texts(*directories):
    return {str(path): path.read_text(encoding="utf-8") for directory in directories for path in directory.iterdir()}


def test_snapshot_records_are_the_schedule_sheet_rows(schedule_api):
    api = schedule_api
    rental = api.seed(lesson("rental", building="Villa", day="Sa", room="K.07", start_time="10:30",
                             end_time="11:15", rental_dates=["2026-10-03"]))
    trial = api.seed(lesson("trial", day="Do", room="2.05", trial_dates=["2026-10-08"]))
    api.seed(lesson("trial", day="Do", room="2.07", trial_dates=["2026-10-01"]), today=date(2026, 9, 1))
    with api.conn() as conn:
        snapshot = publication.take_snapshot(conn, author="admin_one", today=date(2026, 10, 2))
    # The trial whose dates have all passed is removed before the read.
    assert len(snapshot.removed_trials) == 1
    records = {record["block_id"]: record for record in snapshot.data["records"]}
    assert set(records) == {rental["id"], trial["id"]}
    assert records[rental["id"]] == {
        "subject": "Vermietung", "group": "Verein", "teacher": "", "room": "K.07", "building": "Villa",
        "day": "Sa", "start_time": "10:30", "end_time": "11:15", "duration": 45, "lesson_type": "rental",
        "trial_dates_json": "", "rental_dates_json": '["2026-10-03"]', "block_id": rental["id"]}
    assert records[trial["id"]]["trial_dates_json"] == '["2026-10-08"]'
    assert snapshot.data["data_version"] == api.state()["data_version"] and snapshot.data["epoch"] == 1


def test_conflict_refuses_publication_and_no_file_changes(schedule_api, tmp_path, monkeypatch):
    api = schedule_api
    destination = tmp_path / "onedrive"
    destination.mkdir()
    root = project(api, destination)
    previous_outputs(root, destination)
    api.seed(lesson("group", subject="Mathe", teacher="Lehrer A", students="2A"))
    second = api.seed(lesson("individual", subject="Ind. Deutsch", teacher="Lehrer B", students="Max",
                             start_time="10:30", end_time="11:30"))
    before = file_texts(root / "visualiser", destination)
    copies = []
    monkeypatch.setattr(publication, "copy_outputs", lambda *args: copies.append(args) or (True, ""))
    runner = FakeVisualiser()

    outcome, logs = run(api, publication.PUBLISH, runner)
    assert not outcome.ok and outcome.title == "Публикация отклонена"
    assert outcome.details == ["аудитория Villa 1.01: Mo 10:30–11:00 — «Mathe» 10:00–11:00, Villa 1.01 и "
                               "«Ind. Deutsch» 10:30–11:30, Villa 1.01"]
    assert "Файлы не изменены" in outcome.message and outcome.details[0] in outcome.message
    assert runner.calls == [] and copies == [] and mark(api) is None
    assert file_texts(root / "visualiser", destination) == before  # no snapshot file either

    # Preview builds the files anyway: the conflict is only a warning, nothing is copied.
    outcome, logs = run(api, publication.PREVIEW, runner)
    assert outcome.ok and outcome.warnings and len(runner.calls) == 1 and copies == [] and mark(api) is None

    # Without the overlap the publication passes.
    with api.conn() as conn:
        assert repository.delete_lesson(conn, second["id"], expected_version=1, author="seed", epoch=1).ok
    monkeypatch.undo()
    outcome, logs = run(api, publication.PUBLISH, runner)
    assert outcome.ok, outcome.message
    assert all((destination / name).read_text(encoding="utf-8") == "new 1" for name in MAIN_OUTPUTS)


def test_publication_copies_marks_and_admin_sees_the_mark(schedule_api, tmp_path):
    api = schedule_api
    destination = tmp_path / "onedrive"
    destination.mkdir()
    root = project(api, destination)
    group = api.seed(lesson("group", room="K.07"))
    api.seed(lesson("rental", building="Kolibri", room="0.01", start_time="19:00", end_time="21:00"))
    admin, viewer = api.client("admin_one", "admin"), api.client("viewer_one", "viewer")
    data_version = api.state()["data_version"]
    assert admin.get("/api/schedule").json["last_publication"] == {
        "published_at": None, "published_by": None, "data_version": None, "changes_after": False}

    runner = FakeVisualiser()
    outcome, logs = run(api, publication.PUBLISH, runner, lesson_type_filter="group")
    assert outcome.ok, outcome.message
    assert runner.calls == [(["-X", "utf8", "-u", "example_usage_enhanced.py", "--input-json",
                              "schedule_snapshot.json", "--lesson-type", "group"],
                             os.path.join(os.path.normcase(str(root)), "visualiser"))]
    snapshot = json.loads((root / "visualiser" / publication.SNAPSHOT_FILE).read_text(encoding="utf-8"))
    assert len(snapshot["records"]) == 2 and snapshot["data_version"] == data_version
    assert {name: (destination / name).read_text(encoding="utf-8") for name in MAIN_OUTPUTS} == {
        name: "new 2" for name in MAIN_OUTPUTS}
    stored = mark(api)
    assert (stored["published_by"], stored["data_version"], stored["lesson_type_filter"]) == ("admin_one", data_version, "group")
    # The mark is no change of the data.
    assert api.state()["data_version"] == data_version

    page = admin.get("/api/schedule").json["last_publication"]
    assert page == {"published_at": stored["published_at"], "published_by": "admin_one",
                    "data_version": data_version, "changes_after": False}
    assert viewer.get("/api/schedule").json["last_publication"] is None
    assert viewer.get(f"/api/changes?since={data_version}&epoch=1").json["last_publication"] is None
    feed = admin.get(f"/api/changes?since={data_version}&epoch=1").json
    assert feed["last_publication"]["changes_after"] is False
    response = admin.patch(f"/api/lessons/{group['id']}",
                           json={"epoch": 1, "expected_version": 1, "changes": {"teacher": "Neu"}})
    assert response.status_code == 200
    feed = admin.get(f"/api/changes?since={data_version}&epoch=1").json
    assert feed["last_publication"]["changes_after"] is True and feed["lessons"]


def test_failed_copy_or_visualiser_leaves_no_mark(schedule_api, tmp_path):
    api = schedule_api
    project(api, tmp_path / "missing")
    api.seed(lesson("group"))
    outcome, logs = run(api, publication.PUBLISH, FakeVisualiser())
    assert not outcome.ok and "не скопированы" in outcome.message and mark(api) is None
    project(api, None)
    outcome, logs = run(api, publication.PUBLISH, FakeVisualiser(returncode=1))
    assert not outcome.ok and "Визуализатор завершился с ошибкой" in outcome.message and mark(api) is None


def test_html_rules_refuse_group_without_public_fields(schedule_api):
    api = schedule_api
    root = project(api, None)
    api.seed(lesson("group", teacher="", students="2A", subject="Kunst", day="Di", start_time="16:00",
                    end_time="17:00"))
    runner = FakeVisualiser()
    outcome, logs = run(api, publication.PUBLISH, runner)
    assert not outcome.ok
    assert outcome.details == ["Di 16:00–17:00, Villa 1.01, «Kunst»: не заполнено — преподаватель"]
    assert runner.calls == [] and not (root / "visualiser" / publication.SNAPSHOT_FILE).exists()
    # Without group lessons in the output the rule does not apply.
    outcome, logs = run(api, publication.PREVIEW, runner, lesson_type_filter="individual")
    assert outcome.ok and len(runner.calls) == 1


def test_tv_runs_on_its_own_snapshot_without_copy_or_mark(schedule_api):
    api = schedule_api
    root = project(api, None)
    api.seed(lesson("group"))
    runner = FakeVisualiser()
    outcome, logs = run(api, publication.TV, runner, lesson_type_filter="all")
    assert outcome.ok and mark(api) is None
    argv, cwd = runner.calls[0]
    assert "--lesson-type" not in argv and Path(cwd).name == "visualiserTV"
    assert (root / "visualiserTV" / publication.SNAPSHOT_FILE).exists()


@pytest.mark.parametrize("package", ["visualiser", "visualiserTV"])
def test_visualiser_reads_snapshot_with_rooms_unchanged(tmp_path, package):
    processor = importlib.import_module(package + ".data_processor")
    lessons = [
        {"id": "g", "lesson_type": "group", "subject": "Mathe", "students": "2A", "teacher": "T", "room": "K.07",
         "building": "Villa", "day": "Mo", "start_time": "10:00", "end_time": "10:45"},
        {"id": "r", "lesson_type": "rental", "subject": "Vermietung", "students": "", "teacher": "", "room": "0.01",
         "building": "Kolibri", "day": "Mo", "start_time": "19:00", "end_time": "21:00",
         "rental_dates": ["2026-10-05"]},
    ]
    path = tmp_path / "snapshot.json"
    publication.write_snapshot({"format": publication.SNAPSHOT_FORMAT, "records": [
        publication.schedule_record(item) for item in lessons]}, str(path))
    frame = processor.load_snapshot(path)
    assert len(processor.filter_by_lesson_type(frame, "group")) == 1
    days, schedule = processor.process_schedule_data(frame, strip_room_prefix=False)
    assert days == ["Mo"] and [row["room"] for row in schedule["Mo"]] == ["K.07", "0.01"]
    assert schedule["Mo"][1]["rental_dates"] == ["2026-10-05"] and schedule["Mo"][1]["duration"] == 120
    path.write_text(json.dumps({"records": []}), encoding="utf-8")
    with pytest.raises(ValueError):
        processor.load_snapshot(path)


# --- Parity with the former path (Excel -> Modul1 -> optimizer -> optimized_schedule.xlsx) ----

def export_record(lesson_record):
    """A database lesson as a row of the former browser export to Excel."""
    managed = lesson_record["lesson_type"] != "group"
    start, end = lesson_record["start_time"], lesson_record["end_time"]
    return {
        "subject": lesson_record["subject"], "students": lesson_record["students"],
        "teacher": lesson_record["teacher"], "room": lesson_record["room"],
        "building": lesson_record["building"], "day": lesson_record["day"],
        "start_time": start, "end_time": end,
        "duration": publication._minutes(end) - publication._minutes(start),
        "lesson_type": lesson_record["lesson_type"],
        "trial_dates": lesson_record.get("trial_dates") or [],
        "rental_dates": lesson_record.get("rental_dates") or [],
        "block_id": lesson_record["id"] if managed else "", "color": lesson_record["color"],
    }


def run_visualiser_cli(work, *args):
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "visualiser" / "example_usage_enhanced.py"), *args],
        cwd=work, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr
    return (work / "enhanced_schedule_visualization.html").read_text(encoding="utf-8")


def by_day(processed):
    days, schedule = processed
    return {day: sorted((row["subject"], row["group"], row["teacher"], row["room"], row["building"], day,
                         row["start_time"], row["end_time"], row.get("lesson_type", "")) for row in schedule[day])
            for day in days}


def catalog_ids(html):
    match = re.search(r'<script type="application/json" id="trial-intake-catalog">(.*?)</script>', html)
    return [item["id"] for item in json.loads(match.group(1))["lessons"]]


def assert_parity(snapshot, tmp_path):
    pytest.importorskip("ortools.sat.python.cp_model", reason="Real OR-Tools unavailable; no solver substitute")
    from output_utils import export_to_excel
    from reader import ScheduleReader
    from scheduler_base import ScheduleOptimizer
    from visualiser import data_processor

    assert snapshot.conflicts == []
    legacy, current = tmp_path / "legacy", tmp_path / "snapshot"
    legacy.mkdir()
    current.mkdir()
    # Both paths get the records in the snapshot order (the browser export had the page order).
    excel_exporter.create_excel_from_html_data([export_record(item) for item in snapshot.lessons],
                                               str(legacy / "Schedule.xlsx"), sync_metadata=SYNC)
    write_planning_boundary(legacy / "Schedule.xlsx", legacy / "newpref.xlsx")
    reader = ScheduleReader(str(legacy / "newpref.xlsx"))
    optimizer = ScheduleOptimizer(reader.read_excel(), time_interval=5, sync_metadata=reader.sync_metadata)
    assert optimizer.solve(time_limit_seconds=SOLVER_LIMIT_SECONDS)
    assert export_to_excel(optimizer, str(legacy / "optimized_schedule.xlsx"))
    old = data_processor.process_schedule_data(data_processor.load_data(legacy / "optimized_schedule.xlsx"))
    publication.write_snapshot(snapshot.data, str(current / publication.SNAPSHOT_FILE))
    new = data_processor.process_schedule_data(data_processor.load_snapshot(current / publication.SNAPSHOT_FILE),
                                               strip_room_prefix=False)
    assert by_day(new) == by_day(old)

    old_html = run_visualiser_cli(legacy)
    new_html = run_visualiser_cli(current, "--input-json", publication.SNAPSHOT_FILE)
    assert catalog_ids(new_html) == catalog_ids(old_html) and catalog_ids(new_html)
    assert FOOTER.sub("", new_html) == FOOTER.sub("", old_html)
    return by_day(new), catalog_ids(new_html)


def test_parity_with_former_path_on_fixture(schedule_api, tmp_path):
    api = schedule_api
    for item in [
        lesson("group", room="K.07", subject="Mathe", teacher="Lehrer A", students="2A", end_time="10:45"),
        lesson("group", room="2.05", subject="Kunst", teacher="Lehrer B", students="3B"),
        lesson("group", building="Kolibri", room="0.3", day="Di", subject="Schach", teacher="Lehrer C",
               students="Schach 1", start_time="16:00", end_time="17:30"),
        lesson("group", room="1.03", day="Sa", subject="Russisch", teacher="Lehrer D", students="1A, 1B",
               start_time="09:15", end_time="10:00"),
        lesson("individual", room="2.04", day="Mi", teacher="Lehrer A", start_time="14:30", end_time="15:15"),
        lesson("nachhilfe", building="Kolibri", room="2.1", day="Fr", start_time="15:00", end_time="16:00"),
        lesson("trial", room="1.05", day="Do", trial_dates=["2027-01-07"], start_time="17:00", end_time="17:45"),
        lesson("rental", building="Kolibri", room="0.01", start_time="19:00", end_time="21:00"),
        lesson("rental", room="K.08", day="Sa", rental_dates=["2027-01-02"], start_time="10:30", end_time="11:00"),
    ]:
        api.seed(item)
    with api.conn() as conn:
        snapshot = publication.take_snapshot(conn, author="parity", today=API_TODAY)
    days, ids = assert_parity(snapshot, tmp_path)
    assert ("Mathe", "2A", "Lehrer A", "K.07", "Villa", "Mo", "10:00", "10:45", "group") in days["Mo"]
    assert len(ids) == 4


@pytest.mark.skipif(not os.environ.get(PARITY_DB_ENV), reason=f"{PARITY_DB_ENV}: path to a closed database copy")
def test_parity_with_former_path_on_database_copy(tmp_path):
    """Run with SCHEDGEN_PARITY_DB=<closed schedgen.sqlite3, e.g. migrated from current data>."""
    database = tmp_path / "parity.sqlite3"
    shutil.copy2(os.environ[PARITY_DB_ENV], database)  # opening migrates the schema: only the copy
    with open_db(str(database)) as conn:
        snapshot = publication.take_snapshot(conn, author="parity", today=date.today())
    days, ids = assert_parity(snapshot, tmp_path)
    print(f"parity: {sum(map(len, days.values()))} lessons on {len(days)} days, {len(ids)} catalog ids")
