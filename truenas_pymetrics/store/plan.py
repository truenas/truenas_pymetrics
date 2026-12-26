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


def choose_table(
    tables: Sequence[Table], first_rows: Mapping[str, int], start: int, end: int, points: int
) -> tuple[Table, Grid]:
    """Return the table for a range and the grid of its points. The tables begin with the finest one.

    first_rows has the time of the first row at or after the start for each table that has one. A coarse table can
    begin up to 1 hour later than a fine one, although both have the same history."""
    earliest = min(first_rows.values(), default=0)
    usable = [table for table in tables if table.name in first_rows and first_rows[table.name] <= earliest + HOUR]
    table = usable[0] if usable else tables[0]
    grid = make_grid(start, end, table.interval, points)
    for coarser in usable[1:]:
        # Both tables have the rows of these times, but in the coarse one they are much closer together on the disk
        if coarser.interval <= grid.step:
            table = coarser
            grid = make_grid(start, end, table.interval, points)
    return table, grid
