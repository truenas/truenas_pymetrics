from __future__ import annotations

from functools import partial
from io import BufferedReader
from pathlib import Path
import time

from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Options, Peak, Sample
from truenas_pymetrics.rates import field_rate

__all__ = (
    "DISK",
    "FIELDS",
    "KEY_WAIT",
    "RESET_FIELDS",
    "RESET_INDEXES",
    "SECOND_REFRESH",
    "SECTOR",
    "SIZES",
    "DiskCollector",
)

FIELDS = (
    Field(name="rd_ios", kind="total", unit="requests", description="Reads that ended"),
    Field(name="rd_merges", kind="total", unit="requests", description="Reads that were merged into others"),
    Field(name="rd_bytes", kind="total", unit="B", description="Data read"),
    Field(name="rd_ms", kind="total", unit="ms", description="Time of all reads", bits32=True),
    Field(name="wr_ios", kind="total", unit="requests", description="Writes that ended"),
    Field(name="wr_merges", kind="total", unit="requests", description="Writes that were merged into others"),
    Field(name="wr_bytes", kind="total", unit="B", description="Data written"),
    Field(name="wr_ms", kind="total", unit="ms", description="Time of all writes", bits32=True),
    Field(name="in_flight", kind="gauge", unit="requests", description="Requests that run now"),
    Field(name="busy_ms", kind="total", unit="ms", description="Time with at least one request", bits32=True),
    Field(name="weighted_ms", kind="total", unit="ms", description="Time of all requests", bits32=True),
    Field(name="dc_ios", kind="total", unit="requests", description="Discards that ended"),
    Field(name="dc_merges", kind="total", unit="requests", description="Discards that were merged into others"),
    Field(name="dc_bytes", kind="total", unit="B", description="Data discarded"),
    Field(name="dc_ms", kind="total", unit="ms", description="Time of all discards", bits32=True),
    Field(name="fl_ios", kind="total", unit="requests", description="Flushes that ended"),
    Field(name="fl_ms", kind="total", unit="ms", description="Time of all flushes", bits32=True),
)
RESET_FIELDS = tuple(field.name for field in FIELDS if field.kind == "total" and not field.bits32)
RESET_INDEXES = tuple(index for index, field in enumerate(FIELDS) if field.name in RESET_FIELDS)
SIZES = tuple(index for index, field in enumerate(FIELDS) if field.unit == "B")
# The kernel counts sizes in sectors of 512 bytes, also for a disk with larger ones
SECTOR = 512

# How long the first read waits for the keys of disks without a unique serial
KEY_WAIT = 1.0
# udev can be later than the kernel, so the identities are read one more time after a change
SECOND_REFRESH = 60.0


class DiskCollector:
    def __init__(self, options: Options, path: Path = Path("/proc/diskstats")) -> None:
        self.path = path
        self.disks = options.disks
        self.file: BufferedReader | None = None
        self.devices: frozenset[str] | None = None
        self.counts: dict[str, tuple[int, ...]] = {}
        self.refresh_at: float | None = None

    def open(self) -> None:
        self.file = self.path.open("rb")

    def close(self) -> None:
        if self.file is not None:
            self.file.close()
            self.file = None

    def read_counts(self) -> dict[str, tuple[int, ...]]:
        assert self.file is not None
        self.file.seek(0)
        rows = {}
        for line in self.file.read().decode().splitlines():
            parts = line.split()
            numbers = [int(number) for number in parts[3 : 3 + len(FIELDS)]]
            for index in SIZES:
                if index < len(numbers):
                    numbers[index] *= SECTOR
            rows[parts[2]] = tuple(numbers)
        return rows

    def read(self) -> dict[str, Sample]:
        rows = self.read_counts()
        before = self.disks.current()
        first = self.devices is None
        changed = rows.keys() != self.devices
        now = time.monotonic()
        # A disk that took the name of another one begins near zero
        if changed or self.is_lower(rows, before) or (self.refresh_at is not None and now >= self.refresh_at):
            self.disks.refresh()
            if first:
                self.disks.wait(KEY_WAIT)
                # The time of a read is its end. With the counts from before the wait, the next rate is too high.
                rows = self.read_counts()
            self.refresh_at = now + SECOND_REFRESH if changed else None
        self.devices = frozenset(rows)
        self.counts = rows

        samples = {}
        for name, key in self.disks.current().items():
            # After a change, the counts can be from the old disk and the key from the new one, so there is no row
            if name in rows and (first or before.get(name) in (key, None)):
                numbers = rows[name]
                samples[key] = Sample(name=name, values=(*numbers, *[None] * (len(FIELDS) - len(numbers))))
        return samples

    def is_lower(self, rows: dict[str, tuple[int, ...]], disks: dict[str, str]) -> bool:
        for name in disks:
            old, new = self.counts.get(name), rows.get(name)
            if old is not None and new is not None:
                if any(new[index] < old[index] for index in RESET_INDEXES if index < min(len(old), len(new))):
                    return True
        return False


DISK = CollectorSpec(
    name="disk",
    interval=5,
    fields=FIELDS,
    create=DiskCollector,
    peaks=(
        Peak(name="rd_peak", unit="B/s", description="Highest read rate", rate=partial(field_rate, 2)),
        Peak(name="wr_peak", unit="B/s", description="Highest write rate", rate=partial(field_rate, 6)),
        Peak(name="busy_peak", unit="ms/s", description="Highest busy time", rate=partial(field_rate, 9)),
    ),
    reset_fields=RESET_FIELDS,
)
