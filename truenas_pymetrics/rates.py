from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable, Iterator, Sequence

__all__ = ("busy_share", "busy_shares", "field_rate", "gauges", "rate", "rates", "spans")


def rate(value1: int | None, value2: int | None, ts1: float, ts2: float, resets: Iterable[int] = ()) -> float | None:
    """Return the rate of a total between two points, or None when there is no rate.

    There is no rate when a value is missing, when the total went down or when it started again between the points."""
    if value1 is None or value2 is None or value2 < value1 or ts2 <= ts1:
        return None
    if any(ts1 < reset <= ts2 for reset in resets):
        return None
    return (value2 - value1) / (ts2 - ts1)


def field_rate(index: int, old: tuple[int | None, ...], new: tuple[int | None, ...], seconds: float) -> int | None:
    """Return the rate of the field with this index between two reads. A peak gets it as a partial with the index."""
    result = rate(old[index], new[index], 0, seconds)
    return None if result is None else round(result)


def busy_share(old: tuple[int | None, ...], new: tuple[int | None, ...], seconds: float = 0) -> int | None:
    """Return the busy share of a CPU between two reads in thousandths.

    The values are the first eight fields of a cpu line in /proc/stat, and more can follow. The kernel already counts
    guest and guest_nice in user and nice. iowait can go down, and idle then goes up by the same amount."""
    changes = []
    for before, after in zip(old[:8], new[:8], strict=True):
        if before is None or after is None:
            return None
        changes.append(after - before)
    user, nice, system, idle, iowait, irq, softirq, steal = changes
    busy = user + nice + system + irq + softirq + steal
    total = busy + idle + iowait
    if total <= 0:
        return None
    return min(1000, max(0, round(busy * 1000 / total)))


def spans(ts: Sequence[int], present: Iterable[bool], resets: Iterable[int] = ()) -> Iterator[tuple[int, int]]:
    """Yield the indexes of each two points with data that follow each other, also when points between them are missing.

    Two points are left out when the totals started again between them."""
    order = sorted(resets)
    before = None
    for index, has_data in enumerate(present):
        if not has_data:
            continue
        if before is not None and bisect_right(order, ts[before]) == bisect_right(order, ts[index]):
            yield before, index
        before = index


def rates(ts: Sequence[int], values: Sequence[int | None], resets: Iterable[int] = ()) -> list[float | None]:
    """Return the rate of a total at each point since the point before it. The first point never has one.

    Missing points get the rate between the points around them, because the difference of two totals is exact for any
    time. Without this rule, one missing row would look like a stop of all traffic."""
    result: list[float | None] = [None] * len(ts)
    for first, last in spans(ts, (value is not None for value in values), resets):
        result[first + 1 : last + 1] = [rate(values[first], values[last], ts[first], ts[last])] * (last - first)
    return result


def busy_shares(
    ts: Sequence[int], rows: Sequence[tuple[int | None, ...]], resets: Iterable[int] = ()
) -> list[int | None]:
    """Return the busy share of a CPU in thousandths at each point, with the same rules as for rates.

    Each row has the values that busy_share needs."""
    result: list[int | None] = [None] * len(ts)
    for first, last in spans(ts, (None not in row[:8] for row in rows), resets):
        result[first + 1 : last + 1] = [busy_share(rows[first], rows[last])] * (last - first)
    return result


def gauges(values: Sequence[int | None]) -> list[int | None]:
    """Return the values of a gauge, where a single missing point has the value before it.

    A longer gap stays, because nobody knows the values in it."""
    result = list(values)
    for index in range(1, len(values) - 1):
        if values[index] is None and values[index + 1] is not None:
            result[index] = values[index - 1]
    return result
