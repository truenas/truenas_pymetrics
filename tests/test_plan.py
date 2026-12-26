from __future__ import annotations

import pytest

from tests.specs import DISK, T0
from truenas_pymetrics.store.plan import choose_table, make_grid
from truenas_pymetrics.store.schema import collector_tables

DAY = 86400
TABLES = collector_tables(DISK)


def first_rows(start: int, history: dict[str, list[tuple[int, int]]]) -> dict[str, int]:
    """Return the first row at or after the start for tables that have rows in the given ranges."""
    found = {}
    for table in TABLES:
        for begin, end in history.get(table.name, []):
            first = -(-max(begin, start) // table.interval) * table.interval
            if first <= end:
                found[table.name] = first
                break
    return found


def chosen(start: int, history: dict[str, list[tuple[int, int]]]) -> str | None:
    found = first_rows(start, history)
    # With this many points, the step is always the interval of the table
    table, _ = choose_table(TABLES, found, start, start + DAY, 10**6)
    return table.name if found else None


def test_a_full_system_uses_the_finest_table_that_has_the_start() -> None:
    now = T0 + 10
    history = {
        "disk_5s": [(now - 7 * DAY, now)],
        "disk_5m": [(now - 30 * DAY, now)],
        "disk_1h": [(now - 1825 * DAY, now)],
    }
    assert chosen(now - 600, history) == "disk_5s"
    assert chosen(now - 7 * DAY, history) == "disk_5s"
    assert chosen(now - 8 * DAY, history) == "disk_5m"
    assert chosen(now - 30 * DAY, history) == "disk_5m"
    assert chosen(now - 31 * DAY, history) == "disk_1h"
    assert chosen(now + 60, history) is None


def test_a_new_system_uses_the_finest_table_for_each_range() -> None:
    installed = T0 + 1234
    history = {name: [(installed, installed + 2 * 3600)] for name in ("disk_5s", "disk_5m", "disk_1h")}
    assert chosen(installed - 365 * DAY, history) == "disk_5s"
    # In the first minutes, the coarse tables have no rows
    assert chosen(installed - 365 * DAY, {"disk_5s": [(installed, installed + 60)]}) == "disk_5s"


def test_a_raised_limit_does_not_hide_the_older_history() -> None:
    # The limit of the 5 second rows went from 1 day to 7 days two days ago
    now = T0
    history = {
        "disk_5s": [(now - 3 * DAY, now)],
        "disk_5m": [(now - 30 * DAY, now)],
        "disk_1h": [(now - 90 * DAY, now)],
    }
    assert chosen(now - 6 * DAY, history) == "disk_5m"
    assert chosen(now - 2 * DAY, history) == "disk_5s"


def test_a_system_that_was_off_for_60_days() -> None:
    now = T0
    history = {
        "disk_5s": [(now - 3600, now)],
        "disk_5m": [(now - 3600, now)],
        "disk_1h": [(now - 400 * DAY, now - 60 * DAY), (now - 3600, now)],
    }
    assert chosen(now - 30 * DAY, history) == "disk_5s"
    assert chosen(now - 90 * DAY, history) == "disk_1h"


@pytest.mark.parametrize(
    "start, end, interval, points, step",
    [
        (T0, T0 + 3600, 5, 1000, 5),
        (T0, T0 + 5 * 999, 5, 1000, 5),
        (T0, T0 + 5 * 1000, 5, 1000, 10),
        (T0 + 3, T0 + 7 * DAY, 5, 1000, 610),
        (T0, T0 + 1825 * DAY, 3600, 3000, 54000),
        (T0, T0, 5, 2, 5),
        (T0 - 1, T0 + 1, 5, 2, 5),
        (T0 + 1, T0 + DAY, 300, 2, 45000),
    ],
)
def test_the_step_is_the_smallest_that_fits(start: int, end: int, interval: int, points: int, step: int) -> None:
    grid = make_grid(start, end, interval, points)
    assert grid.step == step
    assert len(grid.times) <= points
    assert all(ts % step == 0 for ts in grid.times)
    assert grid.times[0] <= start < grid.times[0] + step
    assert grid.times[-1] <= end < grid.times[-1] + step
    if step > interval:
        smaller = step - interval
        assert end // smaller - start // smaller + 1 > points


@pytest.mark.parametrize(
    "days, points, name, step",
    [
        (1, 2880, "disk_5s", 35),
        (1, 1000, "disk_5s", 90),
        (1, 200, "disk_5m", 600),
        (7, 3000, "disk_5s", 205),
        (7, 1000, "disk_5m", 900),
        (6, 100, "disk_1h", 7200),
    ],
)
def test_a_wide_step_uses_a_coarse_table(days: int, points: int, name: str, step: int) -> None:
    now = T0 + 10
    history = {name: [(now - 7 * DAY - 10, now)] for name in ("disk_5s", "disk_5m", "disk_1h")}
    start = now - days * DAY
    table, grid = choose_table(TABLES, first_rows(start, history), start, now, points)
    assert (table.name, grid.step) == (name, step)
    assert points / 2 < len(grid.times) <= points


def test_a_coarse_table_without_the_start_is_not_used() -> None:
    # The limit of the 5 minute rows is lower than the one of the 5 second rows
    now = T0
    history = {"disk_5s": [(now - 7 * DAY, now)], "disk_5m": [(now - DAY, now)], "disk_1h": [(now - DAY, now)]}
    start = now - 6 * DAY
    table, _ = choose_table(TABLES, first_rows(start, history), start, now, 100)
    assert table.name == "disk_5s"


def test_a_grid_needs_two_points_and_a_range() -> None:
    with pytest.raises(ValueError):
        make_grid(T0, T0 + 5, 5, 1)
    with pytest.raises(ValueError):
        make_grid(T0, T0 - 5, 5, 10)
