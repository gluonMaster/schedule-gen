"""Python equivalent of Modul1.CreateSchedulePlanning for tests: Schedule sheet -> Plannung.

It writes the cells the VBA macro produces; it is deliberately not a VBA execution claim.
"""
import openpyxl

from gear_xls.schedule_exchange import RECORD_COLUMNS, read_sync_metadata, write_sync_metadata


def planning_room(room, building):
    """Modul1: the room gets the first letter of the building unless it starts with it already."""
    letter = str(building or "")[:1].upper()
    room = str(room or "")
    return room if letter and room[:1].upper() == letter else letter + room


def write_planning_boundary(schedule_path, planning_path):
    source = openpyxl.load_workbook(schedule_path)
    target = openpyxl.Workbook()
    planning = target.active
    planning.title = 'Plannung'
    metadata = target.create_sheet('__service_metadata')
    metadata.append(['section_index', 'column_letter', 'lesson_type', 'trial_dates_json', *RECORD_COLUMNS])
    for index, row in enumerate(source['Schedule'].iter_rows(min_row=2, values_only=True)):
        first = 2 + index * 14
        for offset, value in {0: row[0], 1: row[1], 2: row[2], 3: planning_room(row[3], row[4]),
                              7: row[4], 8: row[8], 9: row[5], 10: row[6]}.items():
            planning.cell(first + offset, 2, value)
        if row[9] == 'rental':
            planning.cell(first + 11, 2, row[7])
        metadata.append([index, 'B', row[9], row[10], *row[11:]])
    write_sync_metadata(target, read_sync_metadata(source))
    target.save(planning_path)
    source.close()
    target.close()
