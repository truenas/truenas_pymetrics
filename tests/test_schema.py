from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import sqlite3

import pytest

from tests.specs import ARC, COLLECTORS, DISK, NEWER_DISK, T0, TEMPERATURE, sample
from truenas_pymetrics import collectors
from truenas_pymetrics.store.reader import Reader
from truenas_pymetrics.store.schema import collector_tables, is_damaged, open_database, table_columns
from truenas_pymetrics.store.writer import Writer


def test_new_database_has_large_pages_and_all_tables(path: Path) -> None:
    db = open_database(path, COLLECTORS)
    assert db.execute("PRAGMA page_size").fetchone()[0] == 16384
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert db.execute("PRAGMA synchronous").fetchone()[0] == 0
    assert db.execute("PRAGMA wal_autocheckpoint").fetchone()[0] == 0
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    samples = {"disk_5s", "disk_5m", "disk_1h", "arc_1m", "arc_5m", "arc_1h", "disktemp_5m", "disktemp_1h"}
    assert tables == samples | {"entities", "runs", "resets"}
    db.close()


def test_each_real_collector_has_its_columns(path: Path) -> None:
    db = open_database(path, collectors.COLLECTORS)
    for collector in collectors.COLLECTORS:
        for table in collector_tables(collector):
            columns = table.fields + table.peaks
            assert len(set(columns)) == len(columns)
            assert table_columns(db, table.name) == {"ts", "entity_id", *columns}
    db.close()


def test_only_the_coarse_tables_have_peaks() -> None:
    assert [(t.name, t.interval, t.peaks) for t in collector_tables(DISK)] == [
        ("disk_5s", 5, ()),
        ("disk_5m", 300, ("reads_peak",)),
        ("disk_1h", 3600, ("reads_peak",)),
    ]
    assert [t.interval for t in collector_tables(ARC)] == [60, 300, 3600]
    assert [t.interval for t in collector_tables(TEMPERATURE)] == [300, 3600]


def test_a_new_column_is_null_in_old_rows(path: Path) -> None:
    writer = Writer(path, [DISK])
    writer.write(DISK, T0, {"a": sample(1, 2)})
    writer.close()
    writer = Writer(path, [NEWER_DISK])
    writer.write(NEWER_DISK, T0 + 5, {"a": sample(3, 4, 5)})
    writer.close()
    with Reader(path) as reader:
        result = reader.query(NEWER_DISK, ["reads", "writes"], T0, T0 + 5, 10)
    assert result.entities[0].fields == {"reads": [1, 3], "writes": [None, 5]}


def test_an_older_daemon_writes_to_a_newer_database(path: Path) -> None:
    Writer(path, [NEWER_DISK]).close()
    writer = Writer(path, [DISK])
    writer.write(DISK, T0, {"a": sample(1, 2)})
    writer.close()
    with Reader(path) as reader:
        result = reader.query(NEWER_DISK, ["reads", "writes"], T0, T0, 10)
    assert result.entities[0].fields == {"reads": [1], "writes": [None]}


def test_a_failed_change_of_the_schema_leaves_no_transaction(path: Path) -> None:
    broken = COLLECTORS + (replace(DISK, name="bad name"),)
    with pytest.raises(sqlite3.OperationalError):
        open_database(path, broken)
    db = sqlite3.connect(path)
    assert table_columns(db, "disk_5s") == frozenset()
    db.close()


def test_a_damaged_file_is_not_the_same_as_other_errors(path: Path) -> None:
    path.write_bytes(b"this is not a database" * 1000)
    with pytest.raises(sqlite3.DatabaseError) as damaged:
        open_database(path, COLLECTORS)
    assert is_damaged(damaged.value)
    with pytest.raises(sqlite3.OperationalError) as missing:
        open_database(path.parent / "missing" / "metrics.db", COLLECTORS)
    assert not is_damaged(missing.value)
