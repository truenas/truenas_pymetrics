from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from truenas_pymetrics.collectors.spec import CollectorSpec, Sample, Values

__all__ = ("PEAK_WINDOW", "WRAP", "CollectorState", "Previous", "merge")

PEAK_WINDOW = 300
WRAP = 2**32


@dataclass(frozen=True, slots=True, kw_only=True)
class Previous:
    """What is known about an entity from the reads before.

    known has the last value of each field, also when the last read had none. parts is None when it is not known."""

    raw: Values
    known: Values
    last: Values
    parts: tuple[str, ...] | None


class CollectorState:
    """Extends 32-bit totals to 64 bits, finds resets and keeps the peaks of a collector."""

    def __init__(self, collector: CollectorSpec) -> None:
        self.collector = collector
        self.short = tuple(field.bits32 for field in collector.fields)
        self.has_totals = any(field.kind == "total" for field in collector.fields)
        self.reset_indexes = tuple(collector.index(name) for name in collector.reset_fields)
        self.source_indexes = tuple(collector.index(name) for name in collector.source_fields)
        self.previous: dict[str, Previous] = {}
        self.time: float | None = None
        self.fresh = True
        self.window = 0
        self.peaks: dict[str, list[int | None]] = {}

    def restore(self, rows: Mapping[str, Values]) -> None:
        """Continue from the rows of the same boot that are in the database."""
        self.fresh = False
        for key, values in rows.items():
            raw = tuple(
                value % WRAP if short and value is not None else value
                for value, short in zip(values, self.short, strict=True)
            )
            self.previous[key] = Previous(raw=raw, known=values, last=values, parts=None)

    def update(
        self, ts: int, time: float, samples: Mapping[str, Sample], is_stored: Callable[[str], bool]
    ) -> tuple[dict[str, Sample], list[str]]:
        """Return the rows to store and the keys of the entities whose totals started again.

        time is the monotonic time of the read. A tick can start 1 second late, so ts is not exact enough for peaks."""
        window = -(-ts // PEAK_WINDOW)
        if window != self.window:
            self.window = window
            self.peaks = {}
        rows, resets, now = {}, [], {}
        for key, sample in samples.items():
            before = self.previous.get(key)
            if before is None:
                # The counts of a disk that is connected again can be the same as before
                if self.has_totals and not self.fresh and is_stored(key):
                    resets.append(key)
            elif self.is_reset(before, sample):
                resets.append(key)
                before = None
            values = self.extend(before, sample.values)
            if before is not None and self.time is not None:
                self.add_peaks(key, before.last, values, time - self.time)
            now[key] = Previous(
                raw=sample.values if before is None else merge(before.raw, sample.values),
                known=values if before is None else merge(before.known, values),
                last=values,
                parts=sample.parts,
            )
            rows[key] = replace(sample, values=values)
        self.previous = now
        self.time = time
        self.fresh = False
        return rows, resets

    def is_reset(self, before: Previous, sample: Sample) -> bool:
        # After a start of the daemon the parts from before are not known, and a new part would look like traffic
        if sample.parts != (() if before.parts is None else before.parts):
            return True
        if any((before.last[index] is None) != (sample.values[index] is None) for index in self.source_indexes):
            return True
        for index in self.reset_indexes:
            old, new = before.raw[index], sample.values[index]
            if old is not None and new is not None and new < old:
                return True
        return False

    def extend(self, before: Previous | None, values: Values) -> Values:
        if before is None:
            return values
        result = []
        for value, raw, known, short in zip(values, before.raw, before.known, self.short, strict=True):
            if short and value is not None and raw is not None and known is not None:
                value = known + (value - raw) % WRAP
            result.append(value)
        return tuple(result)

    def add_peaks(self, key: str, old: Values, new: Values, seconds: float) -> None:
        if not self.collector.peaks or seconds <= 0:
            return
        peaks = self.peaks.setdefault(key, [None] * len(self.collector.peaks))
        for index, peak in enumerate(self.collector.peaks):
            rate = peak.rate(old, new, seconds)
            highest = peaks[index]
            if rate is not None and (highest is None or rate > highest):
                peaks[index] = rate

    def current_peaks(self) -> dict[str, tuple[int | None, ...]]:
        """Return the highest rates of the 5 minutes that end at the next multiple of 5 minutes."""
        return {key: tuple(peaks) for key, peaks in self.peaks.items()}


def merge(old: Values, new: Values) -> Values:
    return tuple(before if value is None else value for before, value in zip(old, new, strict=True))
