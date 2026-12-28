from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import batched
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Self
from urllib.parse import quote

from truenas_pymetrics.collectors.spec import CollectorSpec
from truenas_pymetrics.store.plan import Grid, choose_table
from truenas_pymetrics.store.schema import ALL_ENTITIES, Table, collector_tables

__all__ = (
    "ARGUMENTS",
    "LOCK_WAIT",
    "Entity",
    "QueryResult",
    "QueryTooLargeError",
    "Reader",
    "Series",
    "natural_key",
    "open_read_only",
)


# How long a query waits for a locked database, in seconds
LOCK_WAIT = 0.25
# The most columns in one JSON array. The SQLite of TrueNAS allows 127 arguments for a function.
ARGUMENTS = 100


class QueryTooLargeError(Exception):
    """The query has more values than the caller allows."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Entity:
    """An entity in the database. Its name can be old, so do not use it to find a disk."""

    key: str
    name: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class Series:
    """The values of one entity, with one list for each field. The lists fit to the times of the result."""

    key: str
    name: str | None
    fields: dict[str, list[int | None]]
    resets: list[int]


@dataclass(frozen=True, slots=True, kw_only=True)
class QueryResult:
    step: int
    ts: list[int]
    entities: list[Series]
    failovers: list[int]


def natural_key(text: str) -> list[tuple[int, int, str]]:
    """Sort numbers in a text by their value, so that cpu2 comes before cpu10."""
    return [(0, int(part), "") if part.isdecimal() else (1, 0, part) for part in re.split(r"(\d+)", text) if part]


def open_read_only(path: Path) -> sqlite3.Connection | None:
    """Open the database for queries. A missing file gives None."""
    try:
        # The first readers of a database without a writer lock each other out for a moment. The wait is short, because
        # a failover waits for the query.
        return sqlite3.connect(
            f"file:{quote(str(path))}?mode=ro",
            uri=True,
            timeout=LOCK_WAIT,
            isolation_level=None,
            check_same_thread=False,
        )
    except sqlite3.OperationalError:
        if path.exists():
            raise
        return None


class Reader:
    """Runs queries on the database and closes it at the end of the with block.

    A missing file, table or column is the same as no data. check is called before each statement and can raise an
    error to stop a query. interrupt() stops the statement that runs, and another thread can call it."""

    def __init__(self, path: Path, check: Callable[[], None] | None = None) -> None:
        self.check = check
        self.db = open_read_only(path)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        if self.db is not None:
            self.db.close()

    def interrupt(self) -> None:
        if self.db is not None:
            try:
                self.db.interrupt()
            except sqlite3.ProgrammingError:
                # The query has closed the database in the meantime
                pass

    def select(self, sql: str, args: Sequence[object] | dict[str, object] = ()) -> list[tuple[Any, ...]]:
        if self.check is not None:
            self.check()
        return [] if self.db is None else self.db.execute(sql, args).fetchall()

    def rows(self, width: int, sql: str, args: Sequence[object] | dict[str, object] = ()) -> list[list[Any]]:
        """Return the rows of a statement that can have many of them. Their order is not defined.

        Python gives up the GIL for each row that it gets from SQLite. While another thread is busy, it then waits up to
        5 ms for each row. All rows in one JSON text are one row for Python."""
        names = [f"c{number}" for number in range(width)]
        parts = [f"json_group_array(json_array({', '.join(part)}))" for part in batched(names, ARGUMENTS)]
        found = self.select(f"WITH found({', '.join(names)}) AS ({sql}) SELECT {', '.join(parts)} FROM found", args)
        if not found:
            return []
        arrays: list[list[list[Any]]] = [json.loads(text) for text in found[0]]
        for array in arrays[1:]:
            for row, rest in zip(arrays[0], array, strict=True):
                row += rest
        return arrays[0]

    def columns(self, table: str) -> frozenset[str]:
        """Return the names of the columns of a table. A missing table has none."""
        return frozenset(name for (name,) in self.rows(1, "SELECT name FROM pragma_table_info(?)", (table,)))

    def stored_entities(self, collector: str) -> dict[str, tuple[int, str | None]]:
        if not self.columns("entities"):
            return {}
        rows = self.rows(3, "SELECT key, entity_id, name FROM entities WHERE collector = ?", (collector,))
        return {key: (entity_id, name) for key, entity_id, name in rows}

    def entities(self, collector: str) -> list[Entity]:
        """Return all entities of a collector in natural order, also the ones that are gone."""
        stored = self.stored_entities(collector)
        return [Entity(key=key, name=stored[key][1]) for key in sorted(stored, key=natural_key)]

    def query(
        self,
        collector: CollectorSpec,
        fields: Sequence[str],
        start: int,
        end: int,
        points: int,
        keys: Sequence[str] | None = None,
        max_values: int | None = None,
    ) -> QueryResult:
        """Return the values of some fields and peaks. Without keys, the result has all entities of the collector."""
        peaks = [peak.name for peak in collector.peaks if peak.name in fields]
        unknown = set(fields) - {field.name for field in collector.fields} - set(peaks)
        if unknown:
            raise ValueError(f"{collector.name} has no field {', '.join(sorted(unknown))}")
        if self.db is not None:
            # All statements of the query then see the same rows
            self.select("BEGIN")
        try:
            return self.run_query(collector, list(dict.fromkeys(fields)), peaks, start, end, points, keys, max_values)
        finally:
            if self.db is not None and self.db.in_transaction:
                self.db.execute("ROLLBACK")

    def run_query(
        self,
        collector: CollectorSpec,
        fields: list[str],
        peaks: list[str],
        start: int,
        end: int,
        points: int,
        keys: Sequence[str] | None,
        max_values: int | None,
    ) -> QueryResult:
        # A step on a fine table would have no peaks, and a step that is not whole would skip some
        tables = [table for table in collector_tables(collector) if table.peaks or not peaks]
        columns = {table.name: self.columns(table.name) for table in tables}
        first_rows = {}
        for table in tables:
            if columns[table.name]:
                first = self.select(f"SELECT MIN(ts) FROM {table.name} WHERE ts >= ?", (start,))[0][0]
                if first is not None:
                    first_rows[table.name] = first
        table, grid = choose_table(tables, first_rows, start, end, points)

        stored = self.stored_entities(collector.name)
        wanted = sorted(stored, key=natural_key) if keys is None else list(dict.fromkeys(keys))
        times = grid.times
        rows_read = len(times) * (grid.step // table.interval if peaks else 1)
        if max_values is not None and rows_read * len(wanted) * len(fields) > max_values:
            raise QueryTooLargeError(
                f"The query has {rows_read * len(wanted) * len(fields)} values, and the limit is {max_values}"
            )

        present = [field for field in fields if field in columns[table.name]]
        ids = [stored[key][0] for key in wanted if key in stored]
        series: dict[int, dict[str, list[int | None]]] = {
            entity_id: {field: [None] * len(times) for field in fields} for entity_id in ids
        }
        if present and ids and first_rows:
            for ts, entity_id, *values in self.read_rows(table, grid, present, peaks, None if keys is None else ids):
                lists = series.get(entity_id)
                if lists is not None:
                    index = (ts - grid.start) // grid.step
                    for field, value in zip(present, values, strict=True):
                        lists[field][index] = value

        resets = self.resets(grid)
        everywhere = resets.get(ALL_ENTITIES, set())
        result = []
        for key in wanted:
            entity_id, name = stored.get(key, (None, None))
            if entity_id is None:
                result.append(
                    Series(
                        key=key, name=None, fields={f: [None] * len(times) for f in fields}, resets=sorted(everywhere)
                    )
                )
            else:
                own = resets.get(entity_id, set())
                result.append(Series(key=key, name=name, fields=series[entity_id], resets=sorted(everywhere | own)))
        return QueryResult(step=grid.step, ts=list(times), entities=result, failovers=self.failovers(grid))

    def read_rows(
        self, table: Table, grid: Grid, fields: list[str], peaks: list[str], ids: list[int] | None
    ) -> list[list[Any]]:
        """Look up the rows of each wanted time with the primary key.

        A scan of the range would read the rows of all entities. CROSS JOIN makes SQLite begin with the times."""
        args: dict[str, object] = {"first": grid.start, "last": grid.end, "step": grid.step}
        filter_ids = ""
        if ids is not None:
            filter_ids = "AND s.entity_id IN (SELECT value FROM json_each(:ids))"
            args["ids"] = json.dumps(ids)
        width = len(fields) + 2
        if not peaks:
            return self.rows(
                width,
                "WITH RECURSIVE wanted(ts) AS "
                "(SELECT :first UNION ALL SELECT ts + :step FROM wanted WHERE ts + :step <= :last) "
                f"SELECT s.ts, s.entity_id, {', '.join('s.' + field for field in fields)} "
                f"FROM wanted CROSS JOIN {table.name} AS s ON s.ts = wanted.ts {filter_ids}",
                args,
            )
        # A point covers the time since the point before it, and it has the totals of its last row
        args["interval"] = table.interval
        point = "(s.ts + :step - 1) / :step * :step"
        values = ", ".join(
            f"MAX(s.{field})" if field in peaks else f"MAX(CASE WHEN s.ts % :step = 0 THEN s.{field} END)"
            for field in fields
        )
        return self.rows(
            width,
            "WITH RECURSIVE wanted(ts) AS (SELECT :first - :step + :interval "
            "UNION ALL SELECT ts + :interval FROM wanted WHERE ts + :interval <= :last) "
            f"SELECT {point} AS point, s.entity_id, {values} "
            f"FROM wanted CROSS JOIN {table.name} AS s ON s.ts = wanted.ts {filter_ids} GROUP BY point, s.entity_id",
            args,
        )

    def resets(self, grid: Grid) -> dict[int, set[int]]:
        """Return the times of the resets for each entity_id. A reset at the first point is before all rates."""
        found: dict[int, set[int]] = {}
        if self.columns("resets"):
            for ts, entity_id in self.rows(
                2, "SELECT ts, entity_id FROM resets WHERE ts > ? AND ts <= ?", (grid.start, grid.end)
            ):
                found.setdefault(entity_id, set()).add(ts)
        return found

    def failovers(self, grid: Grid) -> list[int]:
        """Return the times when the controller changed from A to B or back. An empty name is a system without HA."""
        if not self.columns("runs"):
            return []
        runs = [(ts, controller) for _, ts, controller in sorted(self.rows(3, "SELECT id, ts, controller FROM runs"))]
        return [
            ts
            for (_, before), (ts, after) in zip(runs, runs[1:])
            if before and after and before != after and grid.start < ts <= grid.end
        ]
