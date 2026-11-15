"""Editor page /schedule from the database: skeleton, embedded data and versioned scripts."""
import hashlib
import json
import os
import re
import shutil

import pytest

from conftest import NEXT_DATE, ROOT, lesson
from gear_xls import editor_page, runtime_paths

REMOVED_SCRIPTS = ("lock_ui.js", "base_sync_ui.js", "conflict_detector.js", "export_to_excel.js")
# Editing changes the page only through the server: no DOM-only drag, create or delete paths.
REMOVED_CODE = ("DragDropService", "initDragAndDrop", "createNewBlock", "initDeleteBlocksObserver",
                "lock_version", "expected_individual_revision", "/api/blocks", "SchedGenLockUI", "/api/restore/")


@pytest.fixture
def page_api(schedule_api):
    # The page versions the files it serves, so the temporary root gets the real ones.
    for folder in ("static", "js_modules"):
        shutil.copytree(ROOT / "gear_xls" / folder, os.path.join(runtime_paths.get_gear_xls_dir(), folder))
    api = schedule_api
    api.seed(lesson("group", room="1.01"))
    api.seed(lesson("individual", room="0.08", start_time="12:00", end_time="12:45", teacher=""))
    api.seed(lesson("trial", day="Di", room="1.03"))
    api.seed(lesson("rental", building="Kolibri", room="0.3", start_time="19:00", end_time="21:00"))
    with api.conn() as conn:
        assert api.repository.add_column(conn, "Villa", "Mi", "2.05", author="seed", epoch=1).ok
    return api


def page(api, login="viewer_one", role="viewer"):
    response = api.client(login, role).get("/schedule")
    assert response.status_code == 200
    return response, response.get_data(as_text=True)


def header_columns(html):
    columns = []
    for building, section in re.findall(r'<div class="schedule-container" data-building="(\w+)">(.*?)</thead>', html, re.S):
        for day, col, room in re.findall(r'<th class="day-(\w+)" data-day="\w+" data-col="(\d+)" data-room="([^"]*)">', section):
            columns.append({"building": building, "day": day, "room": room, "col": int(col)})
    return columns


def test_page_skeleton_and_data_come_from_the_database(page_api):
    api = page_api
    response, html = page(api)
    snapshot = api.client("viewer_one", "viewer").get("/api/schedule").json
    assert response.headers["Cache-Control"] == "no-store"

    # Every column of the data, the explicit empty one included, in the server order.
    columns = header_columns(html)
    assert [{key: c[key] for key in ("building", "day", "room")} for c in columns] == snapshot["columns"]
    assert {"building": "Villa", "day": "Mi", "room": "2.05"} in snapshot["columns"]
    for building, day in {(c["building"], c["day"]) for c in columns}:
        assert [c["col"] for c in columns if (c["building"], c["day"]) == (building, day)] == list(
            range(sum(1 for c in columns if (c["building"], c["day"]) == (building, day))))

    # The rental until 21:00 is inside the grid: 09:00 + 144 steps of 5 minutes.
    time_rows = re.findall(r'<td class="time-cell" data-row="(\d+)" data-col="time">([\d:]*)</td>', html)
    assert time_rows[0] == ("0", "09:00") and time_rows[-1] == ("144", "21:00")
    assert "var gridStart = 540;" in html and "var gridEnd = 1260;" in html

    # The lessons are drawn by the browser from the embedded snapshot of /api/schedule.
    assert "class='activity-block" not in html
    embedded = re.search(r'<script type="application/json" id="schedgen-initial-data">(.*?)</script>', html, re.S)
    assert json.loads(embedded.group(1)) == {key: value for key, value in snapshot.items() if key != "ok"}
    assert len(snapshot["lessons"]) == 4
    assert 'window.USER_ROLE = "viewer";' in html


def test_grid_bounds_cover_the_lessons():
    assert editor_page.grid_bounds([]) == (540, 1200)
    lessons = [{"start_time": "08:10", "end_time": "09:00"}, {"start_time": "18:00", "end_time": "20:05"}]
    assert editor_page.grid_bounds(lessons) == (480, 1260)


def test_page_connects_only_current_scripts_with_content_versions(page_api):
    api = page_api
    _, html = page(api, "editor_one", "editor")
    client = api.client("editor_one", "editor")
    sources = re.findall(r'<script src="([^"]+)"></script>', html)
    assert [source.split("?")[0].lstrip("/") for source in sources] == list(editor_page.HEAD_SCRIPTS + editor_page.PAGE_SCRIPTS)
    # Project bookings: look, card and dialog parts, before the renderer that uses them.
    scripts = list(editor_page.PAGE_SCRIPTS)
    assert scripts.index("static/project_ui.js") < scripts.index("static/lesson_render.js")
    links = re.findall(r'<link rel="stylesheet" href="([^"]+)">', html)
    for url in sources + links:
        path, version = re.fullmatch(r"/([\w/.]+)\?v=([0-9a-f]{12})", url).groups()
        content = (ROOT / "gear_xls" / path).read_bytes()
        assert version == hashlib.sha256(content).hexdigest()[:12]
        served = client.get(url)
        assert served.status_code == 200 and served.data == content
    for name in REMOVED_SCRIPTS:
        assert name not in html
    assert "ConflictDetector" not in html and "collectScheduleData" not in html
    served_code = html + "".join(client.get(url).get_data(as_text=True) for url in sources)
    for name in REMOVED_CODE:
        assert name not in served_code, name
    assert 'id="menuItemAddColumn" onclick="openAddColumnDialog()"' in html
    # Server operations of the admin; the former DOM-only new schedule is gone.
    assert 'id="menuItemNewSchedule" onclick="handleNewSchedule()"' in html
    assert '<button id="exportToExcel" onclick="exportScheduleToExcel()">' in html
    assert "fetch('/api/schedule/new'" in html and "fetch('/export_to_excel'" in html
    assert "_buildFullTable" not in html and "BUILDING_ROOMS" not in html

    # A changed file gets a new URL on the next page.
    auth_ui = os.path.join(runtime_paths.get_static_dir(), "auth_ui.js")
    with open(auth_ui, "a", encoding="utf-8") as handle:
        handle.write("\n// changed\n")
    _, changed = page(api, "editor_one", "editor")
    assert re.search(r'/static/auth_ui\.js\?v=\w+', changed).group(0) not in sources

    rooms = client.get("/rooms").get_data(as_text=True)
    for url in re.findall(r'(?:src|href)="(/static/[^"]+)"', rooms):
        assert re.search(r"\?v=[0-9a-f]{12}$", url), url


def test_page_text_cannot_close_its_scripts(page_api):
    api = page_api
    api.seed(lesson("individual", room="2.01", subject="Ind. </script><b>x", students="Max"))
    _, html = page(api, "viewer</script>", "viewer")
    assert "</script><b>" not in html
    assert json.loads(re.search(r'id="schedgen-initial-data">(.*?)</script>', html, re.S).group(1))


def test_page_without_database_explains_the_failure(page_api):
    os.remove(page_api.db_path)
    response = page_api.client("viewer_one", "viewer").get("/schedule")
    assert response.status_code == 503
    assert "База расписания недоступна" in response.get_data(as_text=True)
    assert not os.path.exists(page_api.db_path)


def test_trial_dates_reach_the_page(page_api):
    _, html = page(page_api)
    data = json.loads(re.search(r'id="schedgen-initial-data">(.*?)</script>', html, re.S).group(1))
    trial = next(item for item in data["lessons"] if item["lesson_type"] == "trial")
    assert trial["trial_dates"] == [NEXT_DATE["Di"]]
