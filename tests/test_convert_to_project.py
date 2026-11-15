"""gear_xls/scripts/convert_to_project.py: lessons into project bookings on a closed database copy."""
import json
import shutil
from datetime import date

import pytest

from conftest import API_TODAY, lesson
from gear_xls.scripts import convert_to_project as script
from gear_xls.storage import db, repository


@pytest.fixture
def copy(schedule_api, tmp_path):
    """A seeded database, closed and copied, with the ids of its lessons by name."""
    api = schedule_api
    ids = {}
    for name, item in {
        "individual": lesson("individual", subject="Frauentreff", room="0.06", day="Di", start_time="12:00",
                             end_time="15:00", color="#123456", metadata={"note": "Raum 0.06"}),
        "trial": lesson("trial", subject="Probe", students="Frauentreff Gruppe", day="Do", room="1.05",
                        trial_dates=["2026-10-08", "2026-10-15"]),
        "rental": lesson("rental", students="Mit Respekt e.V.", day="Sa", room="K.08",
                         rental_dates=["2026-10-03"]),
        "nachhilfe": lesson("nachhilfe", teacher="frauentreff-Team", day="Fr", room="2.04"),
        "group": lesson("group", subject="Frauentreff Kurs", day="Mo", room="1.02"),
        "booking": lesson("project", room="1.06"),
        "other": lesson("individual", subject="Ind. Gitarre", day="Mi"),
        # Overlaps the individual lesson in its room: the report lists it after the conversion.
        "overlap": lesson("group", subject="Kunst", students="3B", room="0.06", day="Di", start_time="14:00",
                          end_time="16:00"),
    }.items():
        ids[name] = api.seed(item)["id"]
    path = tmp_path / "copy.sqlite3"
    shutil.copy2(api.db_path, path)
    return str(path), ids, api.projects_path


def records(path):
    with db.open_db(path) as conn:
        return {item["id"]: item for item in repository.read_state(conn)["lessons"]}


def journal(path):
    with db.open_db(path) as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM change_log ORDER BY seq")]


def make_plan(path, tmp_path, projects_path):
    out = tmp_path / "plan.json"
    assert script.main(["plan", "--db", path, "--out", str(out), "--projects", projects_path]) == 0
    return out, json.loads(out.read_text(encoding="utf-8"))


def save(plan, out):
    out.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")


def test_plan_lists_lessons_that_name_a_project(copy, tmp_path):
    path, ids, projects_path = copy
    before = records(path)
    out, plan = make_plan(path, tmp_path, projects_path)
    assert plan["format"] == script.PLAN_FORMAT and plan["projects"]["mit-respekt"] == "mit Respekt"
    # Not the group lesson, not the booking, not the lesson that names no project; case is ignored.
    assert [(entry["id"], entry["project"], entry["matches"]) for entry in plan["entries"]] == [
        (ids["individual"], "frauentreff", ["frauentreff"]),
        (ids["trial"], "frauentreff", ["frauentreff"]),
        (ids["nachhilfe"], "frauentreff", ["frauentreff"]),
        (ids["rental"], "mit-respekt", ["mit-respekt"]),
    ]
    entry = plan["entries"][0]
    assert entry["version"] == 1 and entry["current"]["subject"] == "Frauentreff"
    assert entry["current"]["color"] == "#123456"
    assert records(path) == before  # plan only reads


def test_apply_converts_once_and_reports_conflicts(copy, tmp_path):
    path, ids, projects_path = copy
    out, plan = make_plan(path, tmp_path, projects_path)
    # The user drops the Nachhilfe entry and moves the rental to another project.
    plan["entries"] = [entry for entry in plan["entries"] if entry["id"] != ids["nachhilfe"]]
    plan["entries"][-1]["project"] = "sozialpaedagogik"
    save(plan, out)
    before = records(path)

    report = script.apply_plan(path, str(out), projects_path=projects_path, today=API_TODAY)
    assert [(item["id"], item["project"]) for item in report["converted"]] == [
        (ids["individual"], "frauentreff"), (ids["trial"], "frauentreff"), (ids["rental"], "sozialpaedagogik")]
    assert report["skipped"] == []
    after = records(path)
    individual = after[ids["individual"]]
    expected = {key: value for key, value in before[ids["individual"]].items() if key != "version"}
    expected.update(lesson_type="project", project="frauentreff", comment="", color=None, rental_dates=[], version=2)
    assert individual == expected  # id, time, room, texts and metadata kept
    assert after[ids["trial"]]["rental_dates"] == ["2026-10-08", "2026-10-15"] and "trial_dates" not in after[ids["trial"]]
    assert after[ids["rental"]]["rental_dates"] == ["2026-10-03"]
    assert after[ids["nachhilfe"]] == before[ids["nachhilfe"]] and after[ids["group"]] == before[ids["group"]]
    rows = journal(path)[-3:]
    assert [(row["author"], row["action"], row["entity_id"], row["lesson_type"]) for row in rows] == [
        ("migration", "update", ids[name], "project") for name in ("individual", "trial", "rental")]
    assert json.loads(rows[0]["before_json"])["lesson_type"] == "individual"
    # A booking conflicts by room only: the group lesson in 0.06 overlaps the converted one.
    assert len(report["conflicts"]) == 1 and "аудитория Villa 0.06: Di 14:00–15:00" in report["conflicts"][0]

    # The same plan again changes nothing.
    data_version = report["data_version"]
    again = script.apply_plan(path, str(out), projects_path=projects_path, today=API_TODAY)
    assert again["converted"] == [] and again["data_version"] == data_version
    assert {item["reason"] for item in again["skipped"]} == {"уже бронь этого проекта"}
    assert records(path) == after


class FixtureToday(date):
    @classmethod
    def today(cls):
        return API_TODAY


def test_lesson_changed_after_the_plan_is_skipped(copy, tmp_path, capsys, monkeypatch):
    path, ids, projects_path = copy
    monkeypatch.setattr(script, "date", FixtureToday)  # the CLI checks dates against today
    out, plan = make_plan(path, tmp_path, projects_path)
    with db.open_db(path) as conn:
        assert repository.update_lesson(conn, ids["trial"], {"teacher": "Neu"}, expected_version=1,
                                        author="editor_one", epoch=1, today=API_TODAY).ok
    report_path = tmp_path / "report.json"
    assert script.main(["apply", "--db", path, "--plan", str(out), "--projects", projects_path,
                        "--report", str(report_path)]) == 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert [item["id"] for item in report["converted"]] == [ids["individual"], ids["nachhilfe"], ids["rental"]]
    assert report["skipped"] == [{"id": ids["trial"], "reason": "запись изменена после плана",
                                  "lesson": "«Probe» (trial) Do 10:00–11:00, Villa 1.05"}]
    assert records(path)[ids["trial"]]["lesson_type"] == "trial"
    assert "Пропущено: 1" in capsys.readouterr().out


def test_refusals_change_nothing(copy, tmp_path, capsys):
    path, ids, projects_path = copy
    out, plan = make_plan(path, tmp_path, projects_path)
    before = records(path)
    plan["entries"][0]["project"] = "unbekannt"
    save(plan, out)
    assert script.main(["apply", "--db", path, "--plan", str(out), "--projects", projects_path]) == 1
    assert "проекта 'unbekannt' нет в файле проектов" in capsys.readouterr().err
    # An open database (a -wal next to it) or a network path is never touched.
    wal = tmp_path / "copy.sqlite3-wal"
    wal.write_bytes(b"")
    with pytest.raises(script.ConversionError, match="База не закрыта"):
        script.make_plan(path, str(tmp_path / "other.json"), projects_path=projects_path)
    wal.unlink()
    with pytest.raises(script.ConversionError, match="сетевому пути"):
        script.check_closed_copy(r"\\server\share\schedgen.sqlite3")
    assert records(path) == before


def test_rules_of_bookings_still_apply(copy, tmp_path):
    path, ids, projects_path = copy
    out, plan = make_plan(path, tmp_path, projects_path)
    plan["entries"] = [entry for entry in plan["entries"] if entry["id"] == ids["trial"]]
    save(plan, out)
    # Every date of the trial has passed: a booking of past dates is refused.
    report = script.apply_plan(path, str(out), projects_path=projects_path, today=date(2026, 10, 20))
    assert report["converted"] == [] and report["skipped"][0]["reason"].startswith("не проходит правила брони: ")
