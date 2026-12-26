from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from truenas_pymetrics.store.schema import HOUR, Table

__all__ = ("Grid", "choose_table", "make_grid")


@dataclass(frozen=True, slots=True, kw_only=True)
class Grid:
    """The times of the points of a query. Each one is a multiple of the step."""

    start: int
    end: int
    step: int

    @property
    def times(self) -> range:
        return range(self.start, self.end + 1, self.step)


def make_grid(start: int, end: int, interval: int, points: int) -> Grid:
    """Return the grid with the smallest step that is a multiple of the interval and gives at most that many points."""
    if points < 2:
        raise ValueError("A query needs at least 2 points")
    if end < start:
        raise ValueError("The end is before the start")
    step = max(1, (end - start) // (interval * points)) * interval
    while end // step - start // step + 1 > points:
        step += interval
    return Grid(start=start // step * step, end=end // step * step, step=step)


def choose_table(tables: Sequence[Table], first_rows: Mapping[str, int]) -> Table | None:
    """Return the finest table that has the start of the range.

    first_rows has the time of the first row at or after the start for each table that has one. A coarse table can
    begin up to 1 hour later than a fine one, although both have the same history."""
    present = [table for table in tables if table.name in first_rows]
    if not present:
        return None
    earliest = min(first_rows[table.name] for table in present)
    return next(table for table in present if first_rows[table.name] <= earliest + HOUR)
