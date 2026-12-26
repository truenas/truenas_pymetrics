from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import sqlite3

from truenas_pymetrics.collectors.spec import CollectorSpec
from truenas_pymetrics.log import RepeatLog
from truenas_pymetrics.store.schema import FIVE_MINUTES, HOUR, collector_tables, is_damaged

__all__ = ("DAY", "Limits", "delete_old_rows")

DAY = 86400


@dataclass(frozen=True, slots=True, kw_only=True)
class Limits:
    """How many days of rows each kind of table keeps. The fine tables are the 5 second and the 1 minute tables."""

    fine_days: int
    five_minute_days: int
    hour_days: int


def delete_old_rows(
    db: sqlite3.Connection, collectors: Iterable[CollectorSpec], limits: Limits, now: int, log: RepeatLog
) -> None:
    """Delete the rows that are older than the limits.

    One call deletes only a part of a long history. This keeps the call short after a user lowers a limit, and it
    limits the damage when the clock is wrong. Each table has its own transaction, because an I/O error drops
    everything that is not committed. Commit new rows before this call."""
    work = [("resets", limits.hour_days, DAY)]
    for collector in collectors:
        for table in collector_tables(collector):
            if table.interval < FIVE_MINUTES:
                work.append((table.name, limits.fine_days, HOUR))
            elif table.interval == FIVE_MINUTES:
                work.append((table.name, limits.five_minute_days, 6 * HOUR))
            else:
                work.append((table.name, limits.hour_days, DAY))
    for name, days, longest in work:
        try:
            oldest = db.execute(f"SELECT MIN(ts) FROM {name}").fetchone()[0]
            limit = now - days * DAY
            if oldest is None or oldest >= limit:
                continue
            db.execute("BEGIN IMMEDIATE")
            db.execute(f"DELETE FROM {name} WHERE ts < ?", (min(limit, oldest + longest),))
            db.execute("COMMIT")
        except sqlite3.Error as error:
            if db.in_transaction:
                db.execute("ROLLBACK")
            if is_damaged(error):
                raise
            log.error(("retention", name), "Cannot delete old rows from %s: %s", name, error)
