"""The former path of the preferences loop for tests: a Schedule workbook -> Plannung (the
Python equivalent of Modul1) -> optimizer -> optimized_schedule.xlsx.

The parity check of the publication (tests/test_publication.py) and the round trip of the
Excel export and loading (tests/test_excel_db.py) build it the same way.
"""
from pathlib import Path

import pytest

from modul1_boundary import write_planning_boundary

SOLVER_LIMIT_SECONDS = 5  # as in the existing solver tests


def optimize_schedule_workbook(schedule_path, work_dir):
    """work_dir/optimized_schedule.xlsx of the real solver; skips the test without OR-Tools."""
    pytest.importorskip("ortools.sat.python.cp_model", reason="Real OR-Tools unavailable; no solver substitute")
    from output_utils import export_to_excel
    from reader import ScheduleReader
    from scheduler_base import ScheduleOptimizer

    work_dir = Path(work_dir)
    planning = work_dir / "newpref.xlsx"
    write_planning_boundary(schedule_path, planning)
    reader = ScheduleReader(str(planning))
    optimizer = ScheduleOptimizer(reader.read_excel(), time_interval=5, sync_metadata=reader.sync_metadata)
    assert optimizer.solve(time_limit_seconds=SOLVER_LIMIT_SECONDS)
    optimized = work_dir / "optimized_schedule.xlsx"
    assert export_to_excel(optimizer, str(optimized))
    return optimized
