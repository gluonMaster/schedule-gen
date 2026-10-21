"""SQLite storage of the schedule: the single source of truth of the web editor.

Modules: db (connections, transactions, schema versions), records (stored lesson
form), repository (transactional reads and writes), legacy_import / legacy_export
(migration from and rollback to the former JSON/HTML/spiski files).
Import through the package (gear_xls.storage.<module>), never flat.
"""
