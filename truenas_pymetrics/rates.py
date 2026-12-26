from __future__ import annotations

from collections.abc import Callable, Iterable

__all__ = ("busy_share", "field_rate", "rate")


def rate(value1: int | None, value2: int | None, ts1: float, ts2: float, resets: Iterable[int] = ()) -> float | None:
    """Return the rate of a total between two points, or None when there is no rate.

    There is no rate when a value is missing, when the total went down or when it started again between the points."""
    if value1 is None or value2 is None or value2 < value1 or ts2 <= ts1:
        return None
    if any(ts1 < reset <= ts2 for reset in resets):
        return None
    return (value2 - value1) / (ts2 - ts1)


def field_rate(
    index: int, scale: int = 1
) -> Callable[[tuple[int | None, ...], tuple[int | None, ...], float], int | None]:
    """Return a function for a peak that gives the rate of one field, multiplied by scale."""

    def peak(old: tuple[int | None, ...], new: tuple[int | None, ...], seconds: float) -> int | None:
        result = rate(old[index], new[index], 0, seconds)
        return None if result is None else round(result * scale)

    return peak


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
