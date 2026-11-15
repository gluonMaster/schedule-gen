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
from former_path import optimize_schedule_workbook
from gear_xls import excel_exporter, publication
from gear_xls.storage import repository
from gear_xls.storage.db import get_meta, open_db

ROOT = Path(__file__).resolve().parents[1]
MAIN_OUTPUTS = publication.OUTPUTS["visualiser"]
SYNC = dict(format_version=1, source_base_revision='', source_individual_revision='', snapshot_scope='full')
FOOTER = re.compile(r'Создано: \d\d\.\d\d\.\d{4} \d\d:\d\d')
PARITY_DB_ENV = "SCHEDGEN_PARITY_DB"


def project(api, destination=None, html=None):
    """config.json of the test root; html: the publication_html block (None: no block)."""
    root = Path(api.db_path).parents[2]
    (root / "visualiserTV").mkdir(exist_ok=True)
    config = {"auto_copy_enabled": destination is not None, "copy_destination_path": str(destination or "")}
    if html is not None:
        config[publication.HTML_CONFIG] = html
    (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
    return root


class FakeVisualiser:
    """run_command that checks the snapshot input and writes new outputs (skip: names it leaves)."""

    def __init__(self, returncode=0, skip=()):
        self.calls = []
        self.returncode = returncode
        self.skip = skip

    def __call__(self, argv, cwd):
        self.calls.append((argv, cwd))
        data = json.loads((Path(cwd) / argv[argv.index("--input-json") + 1]).read_text(encoding="utf-8"))
        assert data["format"] == publication.SNAPSHOT_FORMAT
        names = list(publication.OUTPUTS[Path(cwd).name])
        if "--html-variants" in argv:
            names[1:] = argv[argv.index("--html-variants") + 1:][:2]
        for name in names:
            if name in self.skip:
                continue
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


def test_snapshot_carries_bookings_with_dates_and_project(schedule_api):
    api = schedule_api
    dated = api.seed(lesson("project", project="sozialpaedagogik", subject="Elternabend", day="Do",
                            rental_dates=["2026-10-08"], comment="nur intern"))
    weekly = api.seed(lesson("project", room="0.06", day="Di", start_time="12:00", end_time="15:00"))
    unknown = api.seed(lesson("project", project="alt-projekt", room="1.06"))
    with api.conn() as conn:
        snapshot = publication.take_snapshot(conn, author="admin_one", today=API_TODAY)
    records = {record["block_id"]: record for record in snapshot.data["records"]}
    assert records[dated["id"]] == {
        "subject": "Elternabend", "group": "Frauen", "teacher": "Leitung", "room": "1.01", "building": "Villa",
        "day": "Do", "start_time": "10:00", "end_time": "11:00", "duration": 60, "lesson_type": "project",
        "trial_dates_json": "", "rental_dates_json": '["2026-10-08"]', "block_id": dated["id"],
        "project": "sozialpaedagogik", "project_name": "Sozialpädagogik", "project_label": "Sozialpäd.",
        "project_color": "#00897b"}  # the comment stays in the database
    assert (records[weekly["id"]]["rental_dates_json"], records[weekly["id"]]["project_label"]) == ("[]", "Frauentreff")
    assert {key: records[unknown["id"]][key] for key in ("project_name", "project_label", "project_color")} == {
        "project_name": "alt-projekt", "project_label": "alt-projekt", "project_color": "#78909c"}
    # TV gets no bookings; the conflicts still see every lesson.
    with api.conn() as conn:
        tv = publication.take_snapshot(conn, author="admin_one", today=API_TODAY, bookings=False)
    assert tv.data["records"] == [] and len(tv.lessons) == 3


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


def test_tv_snapshot_has_no_bookings_even_in_the_two_file_mode(schedule_api):
    api = schedule_api
    root = project(api, None, html={"two_files": True})
    api.seed(lesson("group"))
    api.seed(lesson("project", room="0.06"))
    runner = FakeVisualiser()
    outcome, logs = run(api, publication.TV, runner)
    assert outcome.ok and "--html-variants" not in runner.calls[0][0]
    snapshot = json.loads((root / "visualiserTV" / publication.SNAPSHOT_FILE).read_text(encoding="utf-8"))
    assert [record["lesson_type"] for record in snapshot["records"]] == ["group"]


# --- publication_html: a group HTML and a full HTML ---------------------------------------

TWO_FILES = {"two_files": True, "group_file": "Gruppen.html", "full_file": "Alles.html"}
TWO_OUTPUTS = (MAIN_OUTPUTS[0], publication.GROUP_HTML, publication.FULL_HTML)


def test_two_file_mode_builds_three_files_and_copies_them_under_the_config_names(schedule_api, tmp_path):
    api = schedule_api
    destination = tmp_path / "onedrive"
    destination.mkdir()
    root = project(api, destination, html=TWO_FILES)
    api.seed(lesson("group", room="K.07"))
    api.seed(lesson("project", room="0.06"))
    runner = FakeVisualiser()

    outcome, logs = run(api, publication.PREVIEW, runner, lesson_type_filter="all")
    assert outcome.ok and list(destination.iterdir()) == [] and mark(api) is None
    assert runner.calls[0][0][-3:] == ["--html-variants", publication.GROUP_HTML, publication.FULL_HTML]
    assert all((root / "visualiser" / name).read_text(encoding="utf-8") == "new 2" for name in TWO_OUTPUTS)
    assert all(name in outcome.message for name in TWO_OUTPUTS)

    outcome, logs = run(api, publication.PUBLISH, runner, lesson_type_filter="individual")
    assert outcome.ok, outcome.message
    # The PDF follows the GUI filter; the two HTML do not depend on it.
    assert runner.calls[1][0][-4:] == ["individual", "--html-variants", publication.GROUP_HTML, publication.FULL_HTML]
    assert sorted(path.name for path in destination.iterdir()) == ["Alles.html", "Gruppen.html", MAIN_OUTPUTS[0]]
    assert "Файл скопирован: enhanced_schedule_visualization_all.html → Alles.html" in logs
    assert mark(api)["lesson_type_filter"] == "individual"

    # Defaults of the names; a full HTML the visualiser did not rewrite stops the publication.
    project(api, destination, html={"two_files": True})
    outcome, logs = run(api, publication.PUBLISH, FakeVisualiser(skip=(publication.FULL_HTML,)))
    assert not outcome.ok and outcome.message.startswith(
        f"Визуализатор не обновил файлы: {publication.FULL_HTML}") and "Stundenplan_Gruppen.html" not in {
        path.name for path in destination.iterdir()}
    outcome, logs = run(api, publication.PUBLISH, FakeVisualiser())
    assert outcome.ok and {"Stundenplan_Gruppen.html", "Stundenplan_alle_Aktivitaeten.html"} <= {
        path.name for path in destination.iterdir()}


def test_failed_copy_in_the_two_file_mode_leaves_no_mark(schedule_api, tmp_path):
    api = schedule_api
    project(api, tmp_path / "missing", html=TWO_FILES)
    api.seed(lesson("group"))
    outcome, logs = run(api, publication.PUBLISH, FakeVisualiser())
    assert not outcome.ok and "не скопированы" in outcome.message and mark(api) is None


@pytest.mark.parametrize("html", [None, {"two_files": False, "group_file": "Gruppen.html"}])
def test_without_the_option_one_html_of_the_filter_as_before(schedule_api, tmp_path, html):
    api = schedule_api
    destination = tmp_path / "onedrive"
    destination.mkdir()
    root = project(api, destination, html=html)
    api.seed(lesson("group"))
    runner = FakeVisualiser()
    outcome, logs = run(api, publication.PUBLISH, runner, lesson_type_filter="non-group")
    assert outcome.ok
    assert runner.calls[0][0] == ["-X", "utf8", "-u", "example_usage_enhanced.py", "--input-json",
                                  "schedule_snapshot.json", "--lesson-type", "non-group"]
    assert sorted(path.name for path in destination.iterdir()) == sorted(MAIN_OUTPUTS)
    assert publication.html_files(publication.read_html_settings(str(root))) == [MAIN_OUTPUTS[1]]


@pytest.mark.parametrize("html, error", [
    ({"two_files": "yes"}, "two_files"),
    ({"two_files": True, "full_file": "..\\Alles.html"}, "full_file"),
    ({"two_files": True, "group_file": "Gruppen.htm"}, "group_file"),
    ({"two_files": True, "group_file": "A.html", "full_file": "a.HTML"}, "разные имена"),
    (["two_files"], "объектом"),
])
def test_malformed_option_refuses_before_the_visualiser(schedule_api, html, error):
    api = schedule_api
    project(api, None, html=html)
    api.seed(lesson("group"))
    runner = FakeVisualiser()
    outcome, logs = run(api, publication.PREVIEW, runner)
    assert not outcome.ok and outcome.message.startswith("config.json не прочитан") and error in outcome.message
    assert runner.calls == []


def test_button_4_2_opens_both_html_of_the_two_file_mode(schedule_api, monkeypatch):
    from types import SimpleNamespace
    from gui_services import publication_actions

    root = project(schedule_api, None, html=TWO_FILES)
    opened = []
    monkeypatch.setattr(publication_actions.FileManager, "open_web_file",
                        lambda path, description: opened.append(path) or True)
    app = SimpleNamespace(_check_directory=lambda: True, get_program_directory=lambda: str(root),
                          log_action=lambda message: None)
    publication_actions.PublicationActions(app).open_html()
    assert opened == [os.path.join(str(root), "visualiser", name)
                      for name in (publication.GROUP_HTML, publication.FULL_HTML)]
    project(schedule_api, None)
    opened.clear()
    publication_actions.PublicationActions(app).open_html()
    assert opened == [os.path.join(str(root), "visualiser", MAIN_OUTPUTS[1])]


def test_two_file_mode_checks_the_group_html_whatever_the_filter(schedule_api):
    api = schedule_api
    project(api, None, html=TWO_FILES)
    api.seed(lesson("group", teacher=""))
    outcome, logs = run(api, publication.PREVIEW, FakeVisualiser(), lesson_type_filter="individual")
    assert not outcome.ok and outcome.details == ["Mo 10:00–11:00, Villa 1.01, «Mathe»: не заполнено — преподаватель"]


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


def run_visualiser_cli(work, *args, html=MAIN_OUTPUTS[1]):
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "visualiser" / "example_usage_enhanced.py"), *args],
        cwd=work, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr
    return (work / html).read_text(encoding="utf-8")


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
    from visualiser import data_processor

    assert snapshot.conflicts == []
    legacy, current = tmp_path / "legacy", tmp_path / "snapshot"
    legacy.mkdir()
    current.mkdir()
    # Both paths get the records in the snapshot order (the browser export had the page order).
    excel_exporter.create_excel_from_html_data([export_record(item) for item in snapshot.lessons],
                                               str(legacy / "Schedule.xlsx"), sync_metadata=SYNC)
    optimized = optimize_schedule_workbook(legacy / "Schedule.xlsx", legacy)
    old = data_processor.process_schedule_data(data_processor.load_data(optimized))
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


def test_real_visualiser_builds_group_and_full_html_and_a_pdf_without_bookings(schedule_api, tmp_path):
    api = schedule_api
    for item in [
        lesson("group", room="K.07", subject="Mathe", teacher="Lehrer A", students="2A", end_time="10:45"),
        lesson("group", room="2.05", day="Di", subject="Kunst", teacher="Lehrer B", students="Kunst Di 3A"),
        lesson("group", building="Kolibri", room="0.07", day="Mi", subject="English", teacher="Lehrerin E",
               students="Der Kurs befindet sich in der Planung 1", start_time="16:00", end_time="17:00"),
        lesson("individual", room="2.04", day="Mi", subject="Ind. Gitarre", start_time="14:30", end_time="15:15"),
        lesson("rental", building="Kolibri", room="0.01", start_time="19:00", end_time="21:00"),
        lesson("rental", room="K.08", day="Sa", rental_dates=["2027-01-02", "2027-01-09"], start_time="10:30",
               end_time="11:00"),
        lesson("project", room="0.06", day="Di", start_time="12:00", end_time="15:00", comment="geheim"),
        lesson("project", project="sozialpaedagogik", subject="Elternabend", day="Do", room="1.03",
               rental_dates=["2026-10-08"], start_time="18:00", end_time="19:30"),
    ]:
        api.seed(item)
    with api.conn() as conn:
        snapshot = publication.take_snapshot(conn, author="test", today=API_TODAY)
    single, variants = tmp_path / "single", tmp_path / "variants"
    for work in (single, variants):
        work.mkdir()
        publication.write_snapshot(snapshot.data, str(work / publication.SNAPSHOT_FILE))
    before = run_visualiser_cli(single, "--input-json", publication.SNAPSHOT_FILE, "--lesson-type", "group")
    groups = run_visualiser_cli(variants, "--input-json", publication.SNAPSHOT_FILE, "--lesson-type", "all",
                                "--html-variants", publication.GROUP_HTML, publication.FULL_HTML,
                                html=publication.GROUP_HTML)
    full = (variants / publication.FULL_HTML).read_text(encoding="utf-8")
    assert not (variants / MAIN_OUTPUTS[1]).exists()

    # The group HTML is the one of the filter "group", with the same trial-intake catalog.
    assert FOOTER.sub("", groups) == FOOTER.sub("", before)
    assert catalog_ids(groups) == catalog_ids(before) and len(catalog_ids(groups)) == 3
    assert "lesson-booking" not in groups and "lesson-dates" not in groups

    # The full HTML: every type, bookings in the project color with the name (searched), dates.
    assert len(re.findall(r'class="lesson-block"', full)) == 8 and full.count('data-lesson-type="project"') == 2
    assert ('<div class="lesson-subject lesson-booking"><span class="lesson-project" title="Projekt / Проект: '
            'Sozialpädagogik">Sozialpädagogik</span><span class="lesson-booking-title">Elternabend</span></div>') in full
    assert 'data-project="frauentreff" style="background-color: #f4d5e1; border-color: #c2185b;' in full
    assert "📅 08.10.2026</div>" in full and "📅 02.01., 09.01.2027</div>" in full
    assert "geheim" not in full  # comments stay in the editor
    assert catalog_ids(full) == catalog_ids(groups)

    # The PDF follows the filter "all" but never shows bookings.
    pypdf = pytest.importorskip("pypdf", reason="pypdf reads the PDF text")
    text = " ".join(page.extract_text() for page in pypdf.PdfReader(str(variants / MAIN_OUTPUTS[0])).pages)
    assert "Vermietung" in text and "Gitarre" in text
    assert "Elternabend" not in text and "Frauentreff" not in text and "Leitung" not in text


@pytest.mark.skipif(not os.environ.get(PARITY_DB_ENV), reason=f"{PARITY_DB_ENV}: path to a closed database copy")
def test_parity_with_former_path_on_database_copy(tmp_path):
    """Run with SCHEDGEN_PARITY_DB=<closed schedgen.sqlite3, e.g. migrated from current data>."""
    database = tmp_path / "parity.sqlite3"
    shutil.copy2(os.environ[PARITY_DB_ENV], database)  # opening migrates the schema: only the copy
    with open_db(str(database)) as conn:
        snapshot = publication.take_snapshot(conn, author="parity", today=date.today())
    days, ids = assert_parity(snapshot, tmp_path)
    print(f"parity: {sum(map(len, days.values()))} lessons on {len(days)} days, {len(ids)} catalog ids")
