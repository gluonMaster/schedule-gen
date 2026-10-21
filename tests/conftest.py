"""Shared fixture of the database API tests: Flask test client on a temporary project root."""
import importlib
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
            "trial": "Probe Kunst", "rental": "Vermietung"}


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

    @contextmanager
    def conn():
        with db.open_db(db_path) as connection:
            yield connection

    def client(login, role):
        test_client = routes.app.test_client()
        with test_client.session_transaction() as session:
            session.update(login=login, display_name=login.title(), role=role)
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
                           state=state, journal=journal, repository=repository)
