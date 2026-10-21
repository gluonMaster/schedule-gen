"""Connections, transactions and schema versions of the schedule database.

A connection is opened per operation or request and never shared between threads.
Writes are short BEGIN IMMEDIATE transactions; the busy timeout lets concurrent
writers wait for each other instead of failing.
"""
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from gear_xls.storage.schema import SCHEMA_VERSION, migrate_step

BUSY_TIMEOUT_MS = 5000


class StorageError(RuntimeError):
    """The database cannot be opened or has an unexpected shape."""


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path, *, create=False):
    """Open the database with the agreed pragmas and an up-to-date schema.

    Without create=True a missing file is an error, so a wrong path never yields
    a new empty schedule.
    """
    if not create and not os.path.isfile(path):
        raise StorageError(f"База расписания не найдена: {path}")
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
        if str(mode).lower() != "wal":
            raise StorageError(f"SQLite не включил WAL для {path}: {mode}")
        conn.execute("PRAGMA synchronous = FULL")
        conn.execute("PRAGMA foreign_keys = ON")
        _migrate_schema(conn)
    except BaseException:
        conn.close()
        raise
    return conn


@contextmanager
def open_db(path, *, create=False):
    conn = connect(path, create=create)
    try:
        yield conn
    finally:
        conn.close()


def _finish(conn, statement):
    try:
        conn.execute(statement)
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


@contextmanager
def write_transaction(conn):
    """BEGIN IMMEDIATE ... COMMIT; any exception rolls everything back."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    _finish(conn, "COMMIT")


@contextmanager
def read_transaction(conn):
    """One consistent snapshot for several SELECTs."""
    conn.execute("BEGIN DEFERRED")
    try:
        yield conn
    finally:
        if conn.in_transaction:
            conn.execute("ROLLBACK")


def _migrate_schema(conn):
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise StorageError(f"Схема базы v{version} новее кода (v{SCHEMA_VERSION})")
    if version == SCHEMA_VERSION:
        return
    with write_transaction(conn):
        # Another connection may have migrated between the check and the lock.
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        while version < SCHEMA_VERSION:
            version += 1
            migrate_step(conn, version, utc_now())
            conn.execute(f"PRAGMA user_version = {version}")


def integrity_check(conn):
    """PRAGMA integrity_check messages; ["ok"] for a sound file."""
    return [row[0] for row in conn.execute("PRAGMA integrity_check").fetchall()]


def get_meta(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def set_meta(conn, key, value):
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value, ensure_ascii=False)),
    )
