"""Migration of the editor files into SQLite and the reverse export.

A synthetic project is written to tmp_path; the migration takes it as --source-root,
so the working copy is never read or written.
"""
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from gear_xls.day_constants import PUBLIC_SCHEDULE_DAY_SET  # noqa: E402
from gear_xls.lesson_rules import normalize_color  # noqa: E402
from gear_xls.scripts import migrate_to_sqlite as migration  # noqa: E402
from gear_xls.storage import db, repository  # noqa: E402

TODAY = date(2026, 10, 21)


def managed(block_id, lesson_type, building, day, room, start, end, **extra):
    block = {"id": block_id, "lesson_type": lesson_type, "building": building, "day": day, "room": room,
             "start_time": start, "end_time": end, "subject": extra.pop("subject", "Ind. Mathe"),
             "teacher": "Teacher", "students": "Student", "color": "#FFFBD3",
             "start_row": 60, "row_span": 18, "col_index": 2}
    block.update(extra)
    return block


MANAGED = [
    managed("ind-1", "individual", "Villa", "Mo", "1.03", "14:00", "15:30", notes="keep me"),
    managed("nach-1", "nachhilfe", "Kolibri", "Di", "2.3", "15:00", "16:00", subject="Nachhilfe Deutsch",
            color="rgb(255, 251, 211)"),
    managed("trial-future", "trial", "Villa", "So", "1.05", "10:00", "11:00", trial_dates=["2026-10-25"]),
    managed("trial-expired", "trial", "Villa", "Sa", "0.06", "10:00", "11:00", trial_dates=["2026-10-17"]),
    managed("rental-weekly", "rental", "Kolibri", "Mo", "0.01", "19:00", "21:00", subject="Vermietung",
            teacher="", students="Verein", rental_dates=[]),
    managed("rental-dated", "rental", "Villa", "So", "K.07", "12:00", "14:00", subject="Vermietung",
            rental_dates=["2026-11-01", "2026-10-25"]),
]
# As the former publication from the DOM wrote them, with an empty block_id and source_layer "base".
GROUPS = [
    {"subject": "Russisch", "students": "3D", "teacher": "Muster Anna", "room": "2.09", "room_display": "2.09",
     "building": "Villa", "day": "Mo", "start_time": "16:00", "end_time": "17:30", "duration": 90,
     "color": "rgb(85, 250, 194)", "lesson_type": "group", "block_id": "", "source_layer": "base"},
    {"subject": "Kunst", "students": "Kunst Sa", "teacher": "", "room": "3.1", "room_display": "3.1",
     "building": "Kolibri", "day": "Sa", "start_time": "10:05", "end_time": "11:35", "duration": 90,
     "color": "#77ddff", "lesson_type": "group", "block_id": "", "source_layer": "base"},
]
HTML_ONLY_GROUP = {"subject": "Tanz", "students": "Tanz Fr", "teacher": "Beispiel Lena", "room": "1.06",
                   "building": "Villa", "day": "Fr", "start_time": "15:45", "end_time": "17:15",
                   "color": "#aabbcc", "lesson_type": "group"}
COLUMNS = {"Villa": [("Mo", "1.03"), ("Mo", "2.09"), ("Di", "K.08"), ("Fr", "1.06"), ("Sa", "0.06")],
           "Kolibri": [("Mo", "0.01"), ("Di", "2.3"), ("Sa", "3.1")]}
SPISKI = {"disciplins.txt": "Kunst\nkunst\n\nRussisch\n", "groups.txt": "3D\n", "teachers.txt": "Mustermann Jörg\n",
          "kabinets_Villa.txt": "K.07\n1.03\n", "kabinets_Kolibri.txt": "3.1\n"}

# Blocks of GROUPS + [HTML_ONLY_GROUP] as the former generator (HTMLBlockGenerator, removed in
# phase 07) wrote them into schedule.html; the server's page has this form until the migration.
LEGACY_BLOCKS = (
    "<div class='activity-block activity-day-Mo lesson-type-group' data-day='Mo' data-col-index='0' "
    "data-building='Villa' data-room='2.09' data-lesson-type='group' data-start-time='16:00' data-end-time='17:30' "
    "data-start-row='84' data-row-span='18' style='top:1347.0px; left:80px; width:100px; height:274.25px; "
    "background-color:rgb(85, 250, 194); color:#000000; text-shadow:0 0 1px rgba(255, 255, 255, 0.5);'>"
    "<strong>Russisch</strong><br>Muster Anna<br>3D<br>2.09<br>16:00-17:30</div>",
    "<div class='activity-block activity-day-Sa lesson-type-group' data-day='Sa' data-col-index='0' "
    "data-building='Kolibri' data-room='3.1' data-lesson-type='group' data-start-time='10:05' data-end-time='11:35' "
    "data-start-row='13' data-row-span='18' style='top:246.5px; left:80px; width:100px; height:274.25px; "
    "background-color:#77ddff; color:#000000; text-shadow:0 0 1px rgba(255, 255, 255, 0.5);'>"
    "<strong>Kunst</strong><br><br>Kunst Sa<br>3.1<br>10:05-11:35</div>",
    "<div class='activity-block activity-day-Fr lesson-type-group' data-day='Fr' data-col-index='0' "
    "data-building='Villa' data-room='1.06' data-lesson-type='group' data-start-time='15:45' data-end-time='17:15' "
    "data-start-row='81' data-row-span='18' style='top:1300.5px; left:80px; width:100px; height:274.25px; "
    "background-color:#aabbcc; color:#000000; text-shadow:0 0 1px rgba(255, 255, 255, 0.5);'>"
    "<strong>Tanz</strong><br>Beispiel Lena<br>Tanz Fr<br>1.06<br>15:45-17:15</div>",
)


def page_html():
    blocks = "\n".join(LEGACY_BLOCKS)
    containers = []
    for building, columns in COLUMNS.items():
        headers = "".join(f'<th class="day-{day}" data-day="{day}" data-col="{index}" data-room="{room}">'
                          f"{day}<br>{room}</th>" for index, (day, room) in enumerate(columns))
        containers.append(f'<div class="schedule-container" data-building="{building}">\n<table class="schedule-grid">'
                          f'<thead><tr><th class="time-cell">Время</th>{headers}</tr></thead></table>\n</div>')
    return "<html><body>\n" + "\n".join(containers) + "\n" + blocks + "\n</body></html>"


def write_project(root, *, published=True, managed_blocks=None, groups=None, lock=None, restore=None):
    state_dir = root / "gear_xls" / "schedule_state"
    state_dir.mkdir(parents=True)
    (root / "gear_xls" / "html_output").mkdir()
    (root / "spiski").mkdir()
    base_groups = GROUPS if groups is None else groups
    base = {"published_at": "2026-10-01T17:24:17.615917" if published else None,
            "published_by": "admin1" if published else None, "blocks": base_groups if published else []}
    (state_dir / "base_schedule.json").write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
    individual = {"last_modified": "2026-10-01T17:24:17.615917",
                  "blocks": MANAGED if managed_blocks is None else managed_blocks}
    (state_dir / "individual_lessons.json").write_text(json.dumps(individual, ensure_ascii=False), encoding="utf-8")
    (state_dir / "lock.json").write_text(json.dumps(lock or {"holder": None, "version": 3}), encoding="utf-8")
    if restore is not None:
        (state_dir / "restore_status.json").write_text(json.dumps(restore), encoding="utf-8")
    html = page_html()
    (root / "gear_xls" / "html_output" / "schedule.html").write_text(html, encoding="utf-8")
    for name, text in SPISKI.items():
        (root / "spiski" / name).write_text(text, encoding="utf-8")
    return root


def tree_hashes(root):
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


def stored_state(db_path):
    with db.open_db(str(db_path)) as conn:
        return repository.read_state(conn)


def group_fields(block):
    return {"subject": block["subject"], "teacher": block["teacher"], "students": block["students"],
            "room": block["room"], "building": block["building"], "day": block["day"],
            "start_time": block["start_time"], "end_time": block["end_time"],
            "color": normalize_color(block.get("color"))}


ESSENTIAL = ("id", "lesson_type", "building", "day", "room", "start_time", "end_time", "subject", "teacher",
             "students", "trial_dates", "rental_dates", "notes")


def test_published_base_apply_report_and_reverse_export(tmp_path):
    source = write_project(tmp_path / "project")
    before = tree_hashes(source)
    report = migration.dry_run(str(source), str(tmp_path / "dry.json"), today=TODAY)
    assert report["apply_allowed"] and report["sources"]["group_source"] == "base_schedule.json"
    assert report["counts"]["by_type"] == {"group": 2, "individual": 1, "nachhilfe": 1, "trial": 2, "rental": 2}
    assert report["counts"]["by_building"] == {"Villa": 5, "Kolibri": 3}
    assert report["counts"]["columns"] == 8 and report["counts"]["catalog"]["subjects"] == 2
    assert report["catalog"]["subjects"]["duplicates_ignoring_case"] == ["kunst"]
    assert report["expired_trials"] == ["trial-expired"]
    assert [entry["id"] for entry in report["outside_editor_grid"]] == ["rental-weekly"]
    assert report["ids"]["managed_preserved"] == [block["id"] for block in MANAGED]

    db_path = tmp_path / "db" / "schedgen.sqlite3"
    db_path.parent.mkdir()
    migration.apply(str(source), str(db_path), str(tmp_path / "apply.json"), today=TODAY)
    assert tree_hashes(source) == before
    assert sorted(path.name for path in db_path.parent.iterdir()) == ["schedgen.sqlite3"]
    state = stored_state(db_path)
    assert (state["epoch"], state["data_version"]) == (1, 0)
    by_id = {record["id"]: record for record in state["lessons"]}
    assert set(by_id) >= {block["id"] for block in MANAGED}
    assert by_id["nach-1"]["color"] == "#fffbd3" and by_id["ind-1"]["metadata"] == {"notes": "keep me"}
    assert by_id["rental-dated"]["rental_dates"] == ["2026-10-25", "2026-11-01"]
    assert by_id["rental-weekly"]["rental_dates"] == [] and "trial_dates" not in by_id["rental-weekly"]
    groups = [record for record in state["lessons"] if record["lesson_type"] == "group"]
    assert sorted(map(json.dumps, map(group_fields, groups))) == sorted(map(json.dumps, map(group_fields, GROUPS)))
    assert all(record["metadata"] == {} and len(record["id"]) == 36 for record in groups)
    assert {"building": "Villa", "day": "Di", "room": "K.08"} in state["columns"]  # empty column kept
    assert state["catalog"]["teachers"] == ["Mustermann Jörg"]

    out = tmp_path / "legacy"
    migration.export_legacy_files(str(db_path), str(out))
    individual = json.loads((out / "gear_xls/schedule_state/individual_lessons.json").read_text(encoding="utf-8"))
    exported = {block["id"]: block for block in individual["blocks"]}
    for block in MANAGED:
        assert {key: exported[block["id"]].get(key) for key in ESSENTIAL} == {
            key: sorted(block[key]) if key.endswith("_dates") and key in block else block.get(key)
            for key in ESSENTIAL}
        assert normalize_color(exported[block["id"]]["color"]) == normalize_color(block["color"])
        assert "col_index" not in exported[block["id"]]
    assert (exported["ind-1"]["start_row"], exported["ind-1"]["row_span"]) == (60, 18)
    base = json.loads((out / "gear_xls/schedule_state/base_schedule.json").read_text(encoding="utf-8"))
    assert base["published_at"] and sorted(map(json.dumps, map(group_fields, base["blocks"]))) == sorted(
        map(json.dumps, map(group_fields, GROUPS)))
    assert (out / "spiski/disciplins.txt").read_text(encoding="utf-8") == "Kunst\nRussisch\n"

    # The rollback files pass the checks of the former editor (the same rules).
    from gear_xls import lesson_rules
    for block in individual["blocks"]:
        assert lesson_rules.validate_lesson(dict(block)) is None
    for block in base["blocks"]:
        assert lesson_rules.managed_origin_marker(block) is None and block["day"] in PUBLIC_SCHEDULE_DAY_SET
        assert lesson_rules.validate_lesson(dict(block, lesson_type="group")) is None


def test_unpublished_base_takes_group_lessons_from_html(tmp_path):
    source = write_project(tmp_path / "project", published=False)
    db_path = tmp_path / "schedgen.sqlite3"
    report = migration.apply(str(source), str(db_path), str(tmp_path / "apply.json"), today=TODAY)
    assert report["sources"]["group_source"] == "schedule.html"
    groups = [record for record in stored_state(db_path)["lessons"] if record["lesson_type"] == "group"]
    expected = [group_fields(group) for group in GROUPS + [HTML_ONLY_GROUP]]
    assert sorted(map(json.dumps, map(group_fields, groups))) == sorted(map(json.dumps, expected))


@pytest.mark.parametrize("bad_block,key", [
    (managed("ind-sun", "individual", "Villa", "So", "1.03", "10:00", "11:00"), "rejected"),
    (managed("ind-2", "individual", "Villa", "Mo", "1.03", "11:00", "10:00"), "rejected"),
    (managed("trial-legacy", "trial", "Villa", "Mo", "1.03", "10:00", "11:00", subject=" vermietung ",
             trial_dates=["2026-10-26"]), "legacy"),
])
def test_invalid_or_legacy_record_refuses_apply(tmp_path, bad_block, key):
    source = write_project(tmp_path / "project", managed_blocks=MANAGED + [bad_block])
    db_path = tmp_path / "schedgen.sqlite3"
    with pytest.raises(migration.MigrationError):
        migration.apply(str(source), str(db_path), str(tmp_path / "apply.json"), today=TODAY)
    assert list(tmp_path.glob("schedgen.sqlite3*")) == []
    report = json.loads((tmp_path / "apply.json").read_text(encoding="utf-8"))
    assert not report["apply_allowed"] and [entry["id"] for entry in report[key]] == [bad_block["id"]]


def test_repeated_apply_does_not_touch_existing_database(tmp_path):
    source = write_project(tmp_path / "project")
    db_path = tmp_path / "schedgen.sqlite3"
    migration.apply(str(source), str(db_path), str(tmp_path / "first.json"), today=TODAY)
    before = db_path.read_bytes()
    with pytest.raises(migration.MigrationError, match="уже существует"):
        migration.apply(str(source), str(db_path), str(tmp_path / "second.json"), today=TODAY)
    assert db_path.read_bytes() == before
    assert migration.main(["apply", "--source-root", str(source), "--db", str(db_path),
                           "--report", str(tmp_path / "third.json")]) == 1


def test_restore_state_refuses_apply_and_lock_holder_only_warns(tmp_path):
    restoring = write_project(tmp_path / "restoring", restore={"active": False, "recovery_required": True})
    with pytest.raises(migration.MigrationError, match="recovery_required"):
        migration.apply(str(restoring), str(tmp_path / "a.sqlite3"), str(tmp_path / "a.json"), today=TODAY)
    locked = write_project(tmp_path / "locked", lock={"holder": "editor1", "version": 9})
    report = migration.apply(str(locked), str(tmp_path / "b.sqlite3"), str(tmp_path / "b.json"), today=TODAY)
    assert report["editor_lock"]["holder"] == "editor1"
    assert any("editor1" in warning for warning in report["warnings"])
