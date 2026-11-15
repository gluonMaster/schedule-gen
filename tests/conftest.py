"""Shared fixture of the database API tests: Flask test client on a temporary project root."""
import importlib
import json
import os
import sys
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

API_TODAY = date(2026, 10, 1)  # Thursday
# The next date of each weekday from API_TODAY on.
NEXT_DATE = {"Mo": "2026-10-05", "Di": "2026-10-06", "Mi": "2026-10-07", "Do": "2026-10-01",
             "Fr": "2026-10-02", "Sa": "2026-10-03", "So": "2026-10-04"}
SUBJECTS = {"group": "Mathe", "individual": "Ind. Mathe", "nachhilfe": "Nachhilfe Deutsch",
            "trial": "Probe Kunst", "rental": "Vermietung", "project": "Frauentreff"}
# projects.json of the API fixture: name and color are what the pages and the room report show.
TEST_PROJECTS = [
    {"key": "frauentreff", "name": "Frauentreff", "color": "#c2185b"},
    {"key": "sozialpaedagogik", "name": "Sozialpädagogik", "color": "#00897b", "label": "Sozialpäd."},
    {"key": "mit-respekt", "name": "mit Respekt", "color": "#5e35b1"},
]


def lesson(kind="individual", **updates):
    """API payload of a valid lesson of the given type (Villa, Mo, 1.01, 10:00-11:00)."""
    record = {"lesson_type": kind, "building": "Villa", "day": updates.get("day", "Mo"), "room": "1.01",
              "start_time": "10:00", "end_time": "11:00", "subject": SUBJECTS[kind],
              "teacher": "Lehrer", "students": "Max"}
    if kind == "group":
        record.update(students="2A", color="#abcdef")
    if kind == "trial":
        record["trial_dates"] = [NEXT_DATE[record["day"]]]
    if kind == "rental":
        record.update(teacher="", students="Verein", rental_dates=[])
    if kind == "project":
        record.update(teacher="Leitung", students="Frauen", project="frauentreff", rental_dates=[], comment="")
    return {**record, **updates}


@pytest.fixture
def schedule_api(tmp_path, monkeypatch):
    for name in ("gear_xls", "xlsx_initial", "visualiser"):
        (tmp_path / name).mkdir()
    (tmp_path / "gui.py").touch()
    (tmp_path / "gear_xls" / "server_routes.py").touch()
    # Before the first import: logging, the session key and the database stay in tmp_path.
    monkeypatch.setenv("SCHEDGEN_PROJECT_ROOT", str(tmp_path))
    routes = importlib.import_module("gear_xls.server_routes")
    from gear_xls import presence, runtime_paths, schedule_view
    from gear_xls.storage import db, repository

    routes.app.config.update(TESTING=True)
    monkeypatch.setattr(schedule_view, "local_today", lambda: API_TODAY)
    monkeypatch.setattr(presence, "_seen", {})
    db_path = runtime_paths.get_database_path()
    os.makedirs(os.path.dirname(db_path))
    db.connect(db_path, create=True).close()
    projects_path = runtime_paths.get_projects_json_path()
    os.makedirs(os.path.dirname(projects_path), exist_ok=True)
    with open(projects_path, "w", encoding="utf-8") as target:
        json.dump({"projects": TEST_PROJECTS}, target, ensure_ascii=False)

    @contextmanager
    def conn():
        with db.open_db(db_path) as connection:
            yield connection

    def client(login, role, projects=None, lang=None):
        test_client = routes.app.test_client()
        with test_client.session_transaction() as session:
            session.update(login=login, display_name=login.title(), role=role, projects=list(projects or []))
            if lang is not None:  # a session made before phase 05 has no language
                session["lang"] = lang
        return test_client

    def seed(record, today=API_TODAY):
        with conn() as connection:
            result = repository.create_lesson(connection, record, author="seed", epoch=1, today=today)
        assert result.ok, result.message
        return result.value

    def state():
        with conn() as connection:
            return repository.read_state(connection)

    def journal():
        with conn() as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM change_log ORDER BY seq")]

    return SimpleNamespace(app=routes.app, db_path=db_path, conn=conn, client=client, seed=seed,
                           state=state, journal=journal, repository=repository, projects_path=projects_path)
