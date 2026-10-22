"""The trial cleanup rule: a trial is removed when all its valid dates are before today.

repository.prune_expired_trials applies lesson_rules.is_expired_trial to the stored trials;
the cleanup itself (journal, frequency, the feed) is tested in test_sqlite_storage.py and
test_schedule_api_rules.py.
"""
from datetime import date
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from gear_xls import lesson_rules


def _trial_block(block_id="trial-1", day="So", trial_dates=None):
    return {
        "id": block_id,
        "building": "Villa",
        "day": day,
        "room": "1.01",
        "subject": "Trial",
        "teacher": "Teacher",
        "students": "Student",
        "start_time": "10:00",
        "end_time": "11:00",
        "lesson_type": "trial",
        "trial_dates": trial_dates if trial_dates is not None else ["2026-05-24"],
    }


def _regular_block(block_id="lesson-1", day="Mo"):
    return {
        "id": block_id,
        "building": "Villa",
        "day": day,
        "room": "1.01",
        "subject": "Deutsch",
        "teacher": "Teacher",
        "students": "Student",
        "start_time": "10:00",
        "end_time": "11:00",
        "lesson_type": "individual",
    }


def _state(*blocks):
    return {"blocks": list(blocks)}


def _prune(state, today):
    """The rule over a list of records, keeping the order of the rest."""
    today = date.fromisoformat(today)
    removed_ids = [block["id"] for block in state["blocks"] if lesson_rules.is_expired_trial(block, today)]
    state["blocks"] = [block for block in state["blocks"] if block["id"] not in removed_ids]
    return {"removed": len(removed_ids), "removed_ids": removed_ids}


def test_expired_sunday_trial_is_pruned():
    regular = _regular_block()
    state = _state(_trial_block(trial_dates=["2026-05-24"]), regular)

    result = _prune(state, "2026-05-25")

    assert result == {"removed": 1, "removed_ids": ["trial-1"]}
    assert state["blocks"] == [regular]


def test_trial_with_today_date_is_not_pruned():
    trial = _trial_block(trial_dates=["2026-05-24"])
    state = _state(trial)

    result = _prune(state, "2026-05-24")

    assert result == {"removed": 0, "removed_ids": []}
    assert state["blocks"] == [trial]


def test_trial_with_future_max_date_is_not_pruned():
    trial = _trial_block(day="Fr", trial_dates=["2026-05-15", "2026-05-29"])
    state = _state(trial)

    result = _prune(state, "2026-05-22")

    assert result == {"removed": 0, "removed_ids": []}
    assert state["blocks"] == [trial]


def test_trial_expiration_uses_max_date_not_order():
    trial = _trial_block(day="Fr", trial_dates=["2026-05-29", "2026-05-15"])
    state = _state(trial)

    result = _prune(state, "2026-05-22")

    assert result == {"removed": 0, "removed_ids": []}
    assert state["blocks"] == [trial]


def test_invalid_trial_date_is_not_pruned():
    trial = _trial_block(trial_dates=["not-a-date"])
    state = _state(trial)

    result = _prune(state, "2026-05-25")

    assert result == {"removed": 0, "removed_ids": []}
    assert state["blocks"] == [trial]


def test_non_existing_calendar_date_is_not_pruned():
    trial = _trial_block(day="Mo", trial_dates=["2026-02-30"])
    state = _state(trial)

    result = _prune(state, "2026-05-25")

    assert result == {"removed": 0, "removed_ids": []}
    assert state["blocks"] == [trial]


def test_wrong_weekday_trial_date_is_not_pruned():
    trial = _trial_block(day="So", trial_dates=["2026-05-21"])
    state = _state(trial)

    result = _prune(state, "2026-05-22")

    assert result == {"removed": 0, "removed_ids": []}
    assert state["blocks"] == [trial]


def test_missing_or_empty_trial_dates_are_not_pruned():
    missing_dates = _trial_block(block_id="trial-missing")
    missing_dates.pop("trial_dates")
    empty_dates = _trial_block(block_id="trial-empty", trial_dates=[])
    state = _state(missing_dates, empty_dates)

    result = _prune(state, "2026-05-25")

    assert result == {"removed": 0, "removed_ids": []}
    assert state["blocks"] == [missing_dates, empty_dates]


def test_order_of_remaining_blocks_is_preserved():
    first = _regular_block(block_id="lesson-1", day="Mo")
    expired = _trial_block(block_id="trial-expired", trial_dates=["2026-05-24"])
    second = _regular_block(block_id="lesson-2", day="Di")
    future = _trial_block(block_id="trial-future", day="Fr", trial_dates=["2026-05-29"])
    third = _regular_block(block_id="lesson-3", day="Mi")
    state = _state(first, expired, second, future, third)

    result = _prune(state, "2026-05-25")

    assert result == {"removed": 1, "removed_ids": ["trial-expired"]}
    assert state["blocks"] == [first, second, future, third]
