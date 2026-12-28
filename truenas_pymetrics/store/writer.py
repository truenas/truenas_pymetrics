from __future__ import annotations

from collections.abc import Iterable, Mapping, Set
from dataclasses import dataclass
import logging
from pathlib import Path

from truenas_pymetrics.collectors.spec import CollectorSpec, Sample
from truenas_pymetrics.log import RepeatLog
from truenas_pymetrics.store.schema import ALL_ENTITIES, FIVE_MINUTES, HOUR, collector_tables, open_database

__all__ = ("INT64_LIMIT", "Run", "Writer", "logger")

logger = logging.getLogger(__name__)

INT64_LIMIT = 2**63


@dataclass(frozen=True, slots=True, kw_only=True)
class Run:
    """A start of the daemon.

    boot_time is the time of the boot by the clock at this start. It changes when the clock is corrected."""

    ts: int
    boot_id: str
    boot_time: int
    controller: str


class Writer:
    """The only writer of the database.

    All writes go into one open transaction until commit(). After an SQLite error the transaction is gone,
    and with it new entities, so the caller must close this object and open a new one."""

    def __init__(self, path: Path, collectors: Iterable[CollectorSpec]) -> None:
        self.collectors = tuple(collectors)
        self.log = RepeatLog(logger)
        self.db = open_database(path, self.collectors)
        self.entities: dict[tuple[str, str], tuple[int, str | None]] = {
            (collector, key): (entity_id, name)
            for entity_id, collector, key, name in self.db.execute(
                "SELECT entity_id, collector, key, name FROM entities"
            )
        }
        self.named: dict[str, set[str]] = {}
        for (collector, key), (_, name) in self.entities.items():
            if name is not None:
                self.named.setdefault(collector, set()).add(key)

    def begin(self) -> None:
        if not self.db.in_transaction:
            self.db.execute("BEGIN IMMEDIATE")

    def commit(self) -> None:
        if self.db.in_transaction:
            self.db.execute("COMMIT")

    def checkpoint(self) -> None:
        """Move the committed rows from the WAL into the database. This fails while a transaction is open."""
        self.db.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchall()

    def close(self) -> None:
        try:
            self.commit()
            self.checkpoint()
        finally:
            self.db.close()

    def abandon(self) -> None:
        """Close the database without the rows that are not committed."""
        self.db.close()

    def write(
        self,
        collector: CollectorSpec,
        ts: int,
        samples: Mapping[str, Sample],
        peaks: Mapping[str, tuple[int | None, ...]] | None = None,
    ) -> None:
        """Write the rows of one tick to each table of the collector that is due.

        The peaks are the ones of the last 5 minutes. They are needed only at a multiple of 5 minutes."""
        if ts % collector.interval:
            raise ValueError(f"{ts} is not a multiple of {collector.interval}")
        self.begin()
        rows = sorted(
            (self.store_entity(collector.name, key, sample.name), key, self.storable(collector, key, sample.values))
            for key, sample in samples.items()
        )
        self.clear_names(collector.name, samples.keys())
        no_peaks = (None,) * len(collector.peaks)
        for table in collector_tables(collector):
            if ts % table.interval:
                continue
            columns = ("ts", "entity_id") + table.fields + table.peaks
            if not table.peaks:
                values = [(ts, entity_id, *row) for entity_id, _, row in rows]
            elif table.interval == FIVE_MINUTES:
                given = peaks or {}
                values = [(ts, entity_id, *row, *given.get(key, no_peaks)) for entity_id, key, row in rows]
            else:
                highest = self.hour_peaks(collector, ts)
                values = [(ts, entity_id, *row, *highest.get(entity_id, no_peaks)) for entity_id, _, row in rows]
            # A small step of the clock can give the same tick two times
            self.db.executemany(
                f"INSERT OR REPLACE INTO {table.name} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                values,
            )

    def hour_peaks(self, collector: CollectorSpec, ts: int) -> dict[int, tuple[int | None, ...]]:
        """Return the highest peaks of the twelve 5 minute rows of the hour that ends at ts."""
        highest = ", ".join(f"MAX({peak.name})" for peak in collector.peaks)
        rows = self.db.execute(
            f"SELECT entity_id, {highest} FROM {collector.name}_5m WHERE ts > ? AND ts <= ? GROUP BY entity_id",
            (ts - HOUR, ts),
        )
        return {row[0]: row[1:] for row in rows}

    def storable(self, collector: CollectorSpec, key: str, values: tuple[int | None, ...]) -> tuple[int | None, ...]:
        """Replace each value that does not fit in a signed 64-bit integer with None.

        ZFS prints a sum that is below zero for a moment as a number near 2**64."""
        if all(value is None or -INT64_LIMIT <= value < INT64_LIMIT for value in values):
            return values
        result = []
        for field, value in zip(collector.fields, values, strict=True):
            if value is not None and not -INT64_LIMIT <= value < INT64_LIMIT:
                name = f"{collector.name}.{field.name}"
                self.log.error(name, "%s of %s is out of range: %d", name, key, value)
                value = None
            result.append(value)
        return tuple(result)

    def store_entity(self, collector: str, key: str, name: str) -> int:
        """Return the entity_id for a key. Create the entity or update its name when this is needed."""
        known = self.entities.get((collector, key))
        if known is None:
            cursor = self.db.execute(
                "INSERT INTO entities (collector, key, name) VALUES (?, ?, ?)", (collector, key, name)
            )
            entity_id = cursor.lastrowid
            assert entity_id is not None
        elif known[1] == name:
            return known[0]
        else:
            entity_id = known[0]
            self.db.execute("UPDATE entities SET name = ? WHERE entity_id = ?", (name, entity_id))
        self.entities[collector, key] = entity_id, name
        return entity_id

    def clear_names(self, collector: str, present: Set[str]) -> None:
        """Remove the names of entities that are not in the system, because another entity can get the same name."""
        for key in self.named.setdefault(collector, set()) - present:
            entity_id = self.entities[collector, key][0]
            self.db.execute("UPDATE entities SET name = NULL WHERE entity_id = ?", (entity_id,))
            self.entities[collector, key] = entity_id, None
        self.named[collector] = set(present)

    def entity_id(self, collector: str, key: str) -> int | None:
        """Return the entity_id for a key, or None for an entity that has no rows yet."""
        known = self.entities.get((collector, key))
        return None if known is None else known[0]

    def add_reset(self, ts: int, entity_id: int = ALL_ENTITIES) -> bool:
        """Write a reset. Return False when it is already there."""
        self.begin()
        cursor = self.db.execute("INSERT OR IGNORE INTO resets (ts, entity_id) VALUES (?, ?)", (ts, entity_id))
        return cursor.rowcount == 1

    def remove_reset(self, ts: int, entity_id: int = ALL_ENTITIES) -> None:
        self.begin()
        self.db.execute("DELETE FROM resets WHERE ts = ? AND entity_id = ?", (ts, entity_id))

    def add_run(self, run: Run) -> None:
        self.begin()
        self.db.execute(
            "INSERT INTO runs (ts, boot_id, boot_time, controller) VALUES (?, ?, ?, ?)",
            (run.ts, run.boot_id, run.boot_time, run.controller),
        )

    def last_run(self) -> Run | None:
        """Return the last start of the daemon. Its time is not always the highest, because a clock can be wrong."""
        row = self.db.execute("SELECT ts, boot_id, boot_time, controller FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        return None if row is None else Run(ts=row[0], boot_id=row[1], boot_time=row[2], controller=row[3])

    def newest_rows(self, collector: CollectorSpec) -> dict[str, tuple[int | None, ...]]:
        """Return the values of each entity at the newest time in the finest table."""
        table = collector_tables(collector)[0]
        rows = self.db.execute(
            f"SELECT key, {', '.join(table.fields)} FROM {table.name} JOIN entities USING (entity_id) "
            f"WHERE ts = (SELECT MAX(ts) FROM {table.name})"
        )
        return {row[0]: row[1:] for row in rows}

    def newest_time(self) -> int | None:
        """Return the newest time in the 5 second tables."""
        times = [
            self.db.execute(f"SELECT MAX(ts) FROM {collector_tables(collector)[0].name}").fetchone()[0]
            for collector in self.collectors
            if collector.interval == 5
        ]
        return max((ts for ts in times if ts is not None), default=None)

    def delete_tick(self, ts: int) -> None:
        """Delete the rows at one tick. After the clock steps back, these are rows from before the step."""
        self.begin()
        for collector in self.collectors:
            for table in collector_tables(collector):
                if ts % table.interval == 0:
                    self.db.execute(f"DELETE FROM {table.name} WHERE ts = ?", (ts,))
