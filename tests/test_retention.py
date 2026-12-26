from __future__ import annotations

import logging
from pathlib import Path
import sqlite3

import pytest

from tests.specs import ARC, COLLECTORS, DISK, T0, TEMPERATURE, sample
from truenas_pymetrics.log import RepeatLog
from truenas_pymetrics.store.retention import DAY, Limits, delete_old_rows
from truenas_pymetrics.store.schema import PAGE_SIZE, is_damaged
from truenas_pymetrics.store.writer import Writer

LIMITS = Limits(fine_days=7, five_minute_days=30, hour_days=1825)
LOG = RepeatLog(logging.getLogger("test"))


def fill(writer: Writer, table: str, times: list[int]) -> None:
    writer.db.executemany(f"INSERT INTO {table} (ts, entity_id) VALUES (?, 1)", [(ts,) for ts in times])


def times(writer: Writer, table: str) -> list[int]:
    return [row[0] for row in writer.db.execute(f"SELECT ts FROM {table} ORDER BY ts")]


@pytest.mark.parametrize(
    "table, days, longest",
    [
        ("disk_5s", 7, 3600),
        ("arc_1m", 7, 3600),
        ("disk_5m", 30, 6 * 3600),
        ("disktemp_5m", 30, 6 * 3600),
        ("disk_1h", 1825, DAY),
        ("resets", 1825, DAY),
    ],
)
def test_each_table_has_its_limit_and_its_longest_pass(writer: Writer, table: str, days: int, longest: int) -> None:
    limit = T0 - days * DAY
    oldest = limit - 2 * longest
    future = T0 + 400 * DAY
    rows = [oldest, oldest + longest - 1, oldest + longest, limit - 1, limit, T0, future]
    fill(writer, table, rows)
    delete_old_rows(writer.db, COLLECTORS, LIMITS, T0, LOG)
    assert times(writer, table) == rows[2:]
    delete_old_rows(writer.db, COLLECTORS, LIMITS, T0, LOG)
    assert times(writer, table) == rows[4:]
    delete_old_rows(writer.db, COLLECTORS, LIMITS, T0, LOG)
    assert times(writer, table) == rows[4:]


def test_a_gap_does_not_slow_the_deletion(writer: Writer) -> None:
    oldest = T0 - 90 * DAY
    fill(writer, "disk_5s", [oldest, T0 - 8 * DAY, T0])
    for _ in range(2):
        delete_old_rows(writer.db, COLLECTORS, LIMITS, T0, LOG)
    assert times(writer, "disk_5s") == [T0]


def test_a_failure_is_logged_one_time_and_does_not_stop_the_other_tables(
    writer: Writer, caplog: pytest.LogCaptureFixture
) -> None:
    writer.write(TEMPERATURE, T0 - 40 * DAY, {"a": sample(30)})
    writer.write(DISK, T0 - 40 * DAY, {"a": sample(1, 2)})
    writer.commit()
    writer.db.execute("DROP TABLE disk_5s")
    log = RepeatLog(logging.getLogger("test"))
    with caplog.at_level(logging.ERROR):
        for _ in range(2):
            delete_old_rows(writer.db, COLLECTORS, LIMITS, T0, log)
    assert [record.getMessage() for record in caplog.records] == [
        "Cannot delete old rows from disk_5s: no such table: disk_5s"
    ]
    assert times(writer, "disktemp_5m") == []
    assert not writer.db.in_transaction


def test_damage_is_an_error_for_the_caller(path: Path) -> None:
    writer = Writer(path, COLLECTORS)
    writer.write(ARC, T0 - 40 * DAY, {"arc": sample(1)})
    page = writer.db.execute("SELECT rootpage FROM sqlite_master WHERE name = 'arc_1m'").fetchone()[0]
    writer.close()
    with path.open("r+b") as file:
        file.seek((page - 1) * PAGE_SIZE)
        file.write(b"\xff" * PAGE_SIZE)
    writer = Writer(path, COLLECTORS)
    with pytest.raises(sqlite3.DatabaseError) as damaged:
        delete_old_rows(writer.db, COLLECTORS, LIMITS, T0, LOG)
    assert is_damaged(damaged.value)
    writer.abandon()


def test_the_same_error_is_logged_again_after_an_hour(caplog: pytest.LogCaptureFixture) -> None:
    now = 0.0
    log = RepeatLog(logging.getLogger("test"), clock=lambda: now)
    with caplog.at_level(logging.ERROR):
        for now in (0.0, 3599.0, 3600.0):
            log.error("key", "at %d", now)
        log.error("other", "other")
    assert [record.getMessage() for record in caplog.records] == ["at 0", "at 3600", "other"]
