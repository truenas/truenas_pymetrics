from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
import sqlite3

from truenas_pymetrics.collectors.spec import CollectorSpec

__all__ = (
    "ALL_ENTITIES",
    "FIVE_MINUTES",
    "HOUR",
    "PAGE_SIZE",
    "SHARED_TABLES",
    "Table",
    "collector_tables",
    "create_schema",
    "is_damaged",
    "open_database",
    "table_columns",
)

FIVE_MINUTES = 300
HOUR = 3600
PAGE_SIZE = 16384

# The entity_id of a reset that is for all entities
ALL_ENTITIES = 0

SHARED_TABLES = (
    """CREATE TABLE IF NOT EXISTS entities (
        entity_id INTEGER PRIMARY KEY,
        collector TEXT NOT NULL,
        key TEXT NOT NULL,
        name TEXT,
        UNIQUE (collector, key)
    )""",
    """CREATE TABLE IF NOT EXISTS runs (
        id INTEGER PRIMARY KEY,
        ts INTEGER NOT NULL,
        boot_id TEXT NOT NULL,
        boot_time INTEGER NOT NULL,
        controller TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS resets (
        ts INTEGER NOT NULL,
        entity_id INTEGER NOT NULL,
        PRIMARY KEY (ts, entity_id)
    ) WITHOUT ROWID""",
)


@dataclass(frozen=True, slots=True, kw_only=True)
class Table:
    """A sample table of a collector."""

    name: str
    interval: int
    fields: tuple[str, ...]
    peaks: tuple[str, ...]


def collector_tables(collector: CollectorSpec) -> tuple[Table, ...]:
    """Return the sample tables of a collector, with the finest one first."""
    fields = tuple(field.name for field in collector.fields)
    peaks = tuple(peak.name for peak in collector.peaks)
    tables = [
        Table(name=f"{collector.name}_5m", interval=FIVE_MINUTES, fields=fields, peaks=peaks),
        Table(name=f"{collector.name}_1h", interval=HOUR, fields=fields, peaks=peaks),
    ]
    if collector.interval < FIVE_MINUTES:
        suffix = "5s" if collector.interval == 5 else "1m"
        fine = Table(name=f"{collector.name}_{suffix}", interval=collector.interval, fields=fields, peaks=())
        tables.insert(0, fine)
    return tuple(tables)


def table_columns(db: sqlite3.Connection, table: str) -> frozenset[str]:
    """Return the names of the columns of a table. A missing table has none."""
    return frozenset(row[1] for row in db.execute(f"PRAGMA table_info({table})"))


def create_schema(db: sqlite3.Connection, collectors: Iterable[CollectorSpec]) -> None:
    """Create the missing tables and add the missing columns. Nothing is ever removed."""
    db.execute("BEGIN IMMEDIATE")
    try:
        for statement in SHARED_TABLES:
            db.execute(statement)
        for collector in collectors:
            for table in collector_tables(collector):
                wanted = table.fields + table.peaks
                db.execute(
                    f"CREATE TABLE IF NOT EXISTS {table.name} (ts INTEGER NOT NULL, entity_id INTEGER NOT NULL, "
                    + "".join(f"{column} INTEGER, " for column in wanted)
                    + "PRIMARY KEY (ts, entity_id)) WITHOUT ROWID"
                )
                present = table_columns(db, table.name)
                for column in wanted:
                    if column not in present:
                        db.execute(f"ALTER TABLE {table.name} ADD COLUMN {column} INTEGER")
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def open_database(path: Path, collectors: Iterable[CollectorSpec]) -> sqlite3.Connection:
    """Open the database for the one process that writes it, and create it when it is missing."""
    db = sqlite3.connect(path, isolation_level=None)
    try:
        # In the other order, a new database gets pages of 4096 bytes, and this cannot be changed later
        db.execute(f"PRAGMA page_size={PAGE_SIZE}")
        db.execute("PRAGMA journal_mode=WAL")
        # ZFS commits the writes of a process in order, so a power cut loses the last seconds and damages nothing
        db.execute("PRAGMA synchronous=OFF")
        db.execute("PRAGMA wal_autocheckpoint=0")
        create_schema(db, collectors)
    except BaseException:
        db.close()
        raise
    return db


def is_damaged(error: sqlite3.Error) -> bool:
    """Tell if an error means that the file is damaged. A full quota is an I/O error and not damage."""
    code = getattr(error, "sqlite_errorcode", None)
    return code is not None and code & 0xFF in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)
