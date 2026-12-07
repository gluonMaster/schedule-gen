"""The watcher that publishes the public schedule to Netlify (tools/netlify_publish)."""
import json
import logging
import sys
from datetime import datetime, time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "netlify_publish"))

import netlify_api  # noqa: E402
import schedule_diff  # noqa: E402
import settings  # noqa: E402


def lesson(weekday=1, start="15:30", end="16:30", subject="Deutsch", group="Deutsch Mo",
           teacher="Teacher A", room="2.04", building="Villa"):
    return {"weekday": weekday, "start": start, "end": end, "subject": subject, "group": group,
            "teacher": teacher, "room": room, "building": building, "id": "x"}


def page(lessons, stamp="07.12.2026 15:54", body=""):
    catalog = json.dumps({"version": 1, "lessons": lessons})
    return ("<!DOCTYPE html><html><body>" + "<p>filler</p>" * 1000 + body
            + f'<script type="application/json" id="trial-intake-catalog">{catalog}</script>'
            + f'<div class="footer" data-stamp="{stamp}">Stand: {stamp}</div></body></html>\n')


def test_only_the_stamp_differs_means_same():
    old = page([lesson()], stamp="30.11.2026 17:42")
    new = page([lesson()], stamp="07.12.2026 15:54").replace("\n", "\r\n")
    result = schedule_diff.compare(old, new)
    assert result.same
    assert (result.live_stand, result.local_stand) == ("30.11.2026 17:42", "07.12.2026 15:54")


def test_changes_are_described_and_paired_by_similarity():
    old = page([lesson(), lesson(weekday=3, subject="Kunst", group="Kunst Mi"),
                lesson(weekday=2, subject="Schach", group="Schach Di")])
    new = page([lesson(group="Der Kurs befindet sich in der Planung", teacher="Teacher B", room="2.05"),
                lesson(weekday=5, start="10:00", end="11:00", subject="Musik", group="Musik Fr"),
                lesson(weekday=4, start="17:00", end="18:00", subject="Schach", group="Schach Di")])
    text = "\n".join(schedule_diff.compare(old, new).lines)
    assert "Изменены (2):" in text
    assert "группа «Deutsch Mo» → «Der Kurs befindet sich in der Planung»" in text
    assert "кабинет «2.04» → «2.05»" in text
    assert "день «Di» → «Do»" in text and "начало «15:30» → «17:00»" in text
    assert "Новые (1):" in text and "Fr 10:00–11:00 · Musik" in text
    assert "Убраны (1):" in text and "Mi 15:30–16:30 · Kunst" in text


def test_same_courses_other_page_details():
    result = schedule_diff.compare(page([lesson()]), page([lesson()], body="<b>belegt</b>"))
    assert not result.same
    assert "Курсы и время те же" in result.lines[-1]


def test_a_big_drop_of_courses_warns():
    old = page([lesson(start=f"{h:02d}:00") for h in range(8, 18)])
    result = schedule_diff.compare(old, page([lesson()]))
    assert result.warnings and "10 → 1" in result.warnings[0]


@pytest.mark.parametrize("html, problem", [
    (page([lesson()])[:-20], "обрывается"),
    (page([]), "каталога"),
    ("<html></html>", "маленький"),
])
def test_validate_rejects_broken_files(html, problem):
    assert any(problem in p for p in schedule_diff.validate(html))
    assert schedule_diff.validate(page([lesson()])) == []


def test_check_times_and_latest_slot():
    times = settings.parse_times("18:00, 12:45")
    assert times == [time(12, 45), time(18, 0)]
    assert settings.latest_slot(times, datetime(2026, 12, 7, 14, 0)) == datetime(2026, 12, 7, 12, 45)
    assert settings.latest_slot(times, datetime(2026, 12, 7, 9, 0)) == datetime(2026, 12, 6, 18, 0)
    assert settings.latest_slot([], datetime(2026, 12, 7, 9, 0)) is None
    with pytest.raises(settings.ConfigError):
        settings.parse_times("12.45")


class FakeNetlify:
    def __init__(self, files, required):
        self.files, self.required, self.calls = files, required, []

    def __call__(self, method, path, token, body=None, content_type="application/json", timeout=60):
        self.calls.append((method, path, body))
        if path == "/sites/site":
            return {"custom_domain": "stundenplan.example"}
        if path == "/sites/site/files":
            return self.files
        if method == "POST" and path.startswith("/sites/site/deploys"):
            return {"id": "d1", "required": self.required}
        if path == "/deploys/d1":
            return {"id": "d1", "state": "ready"}
        return {}


def test_deploy_keeps_other_files_and_uploads_only_index(monkeypatch):
    content = b"<html>new</html>"
    sha = netlify_api.hashlib.sha1(content).hexdigest()
    fake = FakeNetlify([{"path": "/index.html", "sha": "old"}, {"path": "/logo.png", "sha": "logo"}],
                       required=[sha])
    monkeypatch.setattr(netlify_api, "_request", fake)
    deploy = netlify_api.deploy_index("site", "stundenplan.example", "t", content, False, "T",
                                      logging.getLogger("test"))
    assert deploy["state"] == "ready"
    post = next(c for c in fake.calls if c[0] == "POST")
    assert post[2] == {"files": {"/index.html": sha, "/logo.png": "logo"}, "draft": False}
    assert ("PUT", "/deploys/d1/files/index.html", content) in fake.calls


def test_deploy_refuses_a_wrong_site_and_unknown_uploads(monkeypatch):
    log = logging.getLogger("test")
    fake = FakeNetlify([{"path": "/index.html", "sha": "old"}], required=["other"])
    monkeypatch.setattr(netlify_api, "_request", fake)
    with pytest.raises(netlify_api.NetlifyError, match="не обслуживает"):
        netlify_api.deploy_index("site", "other.example", "t", b"x", False, "T", log)
    with pytest.raises(netlify_api.NetlifyError, match="заново загрузить"):
        netlify_api.deploy_index("site", "stundenplan.example", "t", b"x", False, "T", log)
    assert ("POST", "/deploys/d1/cancel", None) in fake.calls
