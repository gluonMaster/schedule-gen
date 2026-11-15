"""Schema of the schedule database, versioned by PRAGMA user_version.

Each step runs inside the caller's write transaction. Statements are executed one
by one: sqlite3.executescript() would commit the open transaction first.
"""
import json

SCHEMA_VERSION = 3
INITIAL_EPOCH = 1
CATALOG_KEYS = ("subjects", "groups", "teachers", "rooms_Villa", "rooms_Kolibri")

_DAYS_SQL = "('Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So')"
_CATALOGS_SQL = "(" + ", ".join(f"'{key}'" for key in CATALOG_KEYS) + ")"


def _change_log_sql(table, actions, entities):
    return f"""CREATE TABLE {table} (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        changed_at TEXT NOT NULL,
        author TEXT NOT NULL,
        action TEXT NOT NULL CHECK (action IN {_sql_list(actions)}),
        entity TEXT NOT NULL CHECK (entity IN {_sql_list(entities)}),
        entity_id TEXT NOT NULL,
        lesson_type TEXT,
        before_json TEXT,
        after_json TEXT
    )"""


def _sql_list(values):
    return "(" + ", ".join(f"'{value}'" for value in values) + ")"


_V1 = (
    # Epoch, migration details, cleanup and publication marks; values are JSON.
    """CREATE TABLE meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    ) WITHOUT ROWID""",
    # All lessons of all types. Derived grid values (rows, columns, duration) are not stored.
    f"""CREATE TABLE lessons (
        id TEXT PRIMARY KEY,
        lesson_type TEXT NOT NULL
            CHECK (lesson_type IN ('group', 'individual', 'nachhilfe', 'trial', 'rental')),
        building TEXT NOT NULL CHECK (building <> ''),
        day TEXT NOT NULL CHECK (day IN {_DAYS_SQL}),
        room TEXT NOT NULL CHECK (room <> ''),
        start_time TEXT NOT NULL,
        end_time TEXT NOT NULL CHECK (end_time > start_time),
        subject TEXT NOT NULL CHECK (subject <> ''),
        teacher TEXT NOT NULL DEFAULT '',
        students TEXT NOT NULL DEFAULT '',
        color TEXT,
        trial_dates TEXT CHECK ((lesson_type = 'trial') = (trial_dates IS NOT NULL)),
        rental_dates TEXT CHECK ((lesson_type = 'rental') = (rental_dates IS NOT NULL)),
        metadata TEXT NOT NULL DEFAULT '{{}}',
        version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
    )""",
    "CREATE INDEX lessons_by_column ON lessons (building, day, room)",
    # Explicit room columns, including empty ones; the page adds the rooms of lessons.
    f"""CREATE TABLE room_columns (
        building TEXT NOT NULL CHECK (building <> ''),
        day TEXT NOT NULL CHECK (day IN {_DAYS_SQL}),
        room TEXT NOT NULL CHECK (room <> ''),
        PRIMARY KEY (building, day, room)
    ) WITHOUT ROWID""",
    # value_key = value.casefold(): unique ignoring case, also for non-ASCII letters.
    f"""CREATE TABLE catalog_items (
        id INTEGER PRIMARY KEY,
        catalog TEXT NOT NULL CHECK (catalog IN {_CATALOGS_SQL}),
        value TEXT NOT NULL CHECK (value <> ''),
        value_key TEXT NOT NULL,
        UNIQUE (catalog, value_key)
    )""",
    # The last seq is the data_version. States are full JSON records before/after.
    _change_log_sql("change_log", ("create", "update", "delete"), ("lesson", "column", "catalog")),
    "CREATE INDEX change_log_by_entity ON change_log (entity, entity_id, seq)",
)

# v2: a mass replacement (restore, optimizer result, new schedule) is one journal row
# "replace" of the entity "dataset"; its states are summaries, the full ones are in backups.
# SQLite cannot change a CHECK, so the journal is rebuilt with its rows and seq counter.
_V2 = (
    _change_log_sql("change_log_v2", ("create", "update", "delete", "replace"),
                    ("lesson", "column", "catalog", "dataset")),
    "INSERT INTO change_log_v2 SELECT * FROM change_log",
    "DROP TABLE change_log",
    "ALTER TABLE change_log_v2 RENAME TO change_log",
    "CREATE INDEX change_log_by_entity ON change_log (entity, entity_id, seq)",
)


# v3: project bookings. lesson_type "project" with its project key and a comment; the booking
# dates of rentals and projects share rental_dates. A CHECK cannot change either, so lessons is
# rebuilt with its rows in rowid order (the order of read_state).
_LESSON_COLUMNS_V2 = ("id, lesson_type, building, day, room, start_time, end_time, subject, teacher, "
                      "students, color, trial_dates, rental_dates, metadata, version")
_V3 = (
    f"""CREATE TABLE lessons_v3 (
        id TEXT PRIMARY KEY,
        lesson_type TEXT NOT NULL
            CHECK (lesson_type IN ('group', 'individual', 'nachhilfe', 'trial', 'rental', 'project')),
        building TEXT NOT NULL CHECK (building <> ''),
        day TEXT NOT NULL CHECK (day IN {_DAYS_SQL}),
        room TEXT NOT NULL CHECK (room <> ''),
        start_time TEXT NOT NULL,
        end_time TEXT NOT NULL CHECK (end_time > start_time),
        subject TEXT NOT NULL CHECK (subject <> ''),
        teacher TEXT NOT NULL DEFAULT '',
        students TEXT NOT NULL DEFAULT '',
        color TEXT,
        trial_dates TEXT CHECK ((lesson_type = 'trial') = (trial_dates IS NOT NULL)),
        rental_dates TEXT CHECK ((lesson_type IN ('rental', 'project')) = (rental_dates IS NOT NULL)),
        project TEXT CHECK ((lesson_type = 'project') = (project IS NOT NULL AND project <> '')),
        comment TEXT NOT NULL DEFAULT '' CHECK (lesson_type = 'project' OR comment = ''),
        metadata TEXT NOT NULL DEFAULT '{{}}',
        version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
    )""",
    f"INSERT INTO lessons_v3 ({_LESSON_COLUMNS_V2}) SELECT {_LESSON_COLUMNS_V2} FROM lessons ORDER BY rowid",
    "DROP TABLE lessons",
    "ALTER TABLE lessons_v3 RENAME TO lessons",
    "CREATE INDEX lessons_by_column ON lessons (building, day, room)",
)


def migrate_step(conn, version, now):
    """Bring the schema from version - 1 to version."""
    if version == 1:
        for statement in _V1:
            conn.execute(statement)
        conn.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            [("epoch", json.dumps(INITIAL_EPOCH)), ("created_at", json.dumps(now))],
        )
        return
    if version == 2:
        last_seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'change_log'").fetchone()
        for statement in _V2:
            conn.execute(statement)
        if last_seq:  # AUTOINCREMENT never reuses a number, also one of a row that is gone
            conn.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'change_log'", (last_seq[0],))
        return
    if version == 3:
        for statement in _V3:
            conn.execute(statement)
        return
    raise ValueError(f"No schema step to v{version}")
