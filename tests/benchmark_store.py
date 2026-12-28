from __future__ import annotations

import argparse
from functools import partial
from pathlib import Path
import random
import time

from tests.specs import no_collector
from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Peak, Sample
from truenas_pymetrics.rates import field_rate
from truenas_pymetrics.store import Reader, Writer

START = 1_800_000_000
FIELDS = tuple(Field(name=f"field{number}", kind="total", unit="", description="") for number in range(17))
PEAKS = tuple(
    Peak(name=f"peak{number}", unit="", description="", rate=partial(field_rate, number)) for number in range(3)
)
DISK = CollectorSpec(name="disk", interval=5, fields=FIELDS, create=no_collector, peaks=PEAKS)


def fill(path: Path, disks: int, hours: float) -> None:
    """Write the rows of simulated disks with the same commits and checkpoints as the daemon."""
    numbers = random.Random(1)
    keys = [f"{{serial_lunid}}S{number:06}_5000{number:012}" for number in range(disks)]
    totals = [[numbers.randrange(2**36) for _ in FIELDS] for _ in keys]
    # Random numbers for each value would take longer than the writes
    steps = [[numbers.randrange(2**14) for _ in FIELDS] for _ in range(997)]
    ticks = int(hours * 720)
    writer = Writer(path, [DISK])
    spent = 0.0
    longest = 0.0
    for tick in range(ticks + 1):
        ts = START + tick * 5
        samples = {}
        for number, key in enumerate(keys):
            totals[number] = [a + b for a, b in zip(totals[number], steps[(tick * 31 + number) % 997])]
            samples[key] = Sample(name=f"sd{number}", values=tuple(totals[number]))
        peaks = {key: (tick, tick, tick) for key in keys} if ts % 300 == 0 else None
        begin = time.perf_counter()
        writer.write(DISK, ts, samples, peaks)
        if ts % 60 == 0:
            writer.commit()
        if ts % 300 == 0:
            writer.checkpoint()
        took = time.perf_counter() - begin
        spent += took
        longest = max(longest, took)
    writer.close()
    size = path.stat().st_size
    print(f"{ticks} ticks of {disks} disks, {size / 1e6:.0f} MB, {size / ticks / disks:.0f} bytes for each row")
    print(
        f"write: {spent / ticks * 1000:.1f} ms for each tick, {spent / ticks / 5:.2%} of a core, worst {longest:.2f} s"
    )


def read(path: Path, points: int) -> None:
    """Time queries for one disk. Each query uses another disk, but only the first one has no cached data."""
    with Reader(path) as reader:
        keys = [entity.key for entity in reader.entities("disk")]
        first, last = reader.select("SELECT MIN(ts), MAX(ts) FROM disk_5s")[0]
        queries = (("totals", ["field2", "field6"]), ("totals and peaks", ["field2", "peak0"]))
        for number, (name, fields) in enumerate(queries):
            begin = time.perf_counter()
            result = reader.query(DISK, fields, first, last, points, keys=[keys[len(keys) // 2 + number]])
            took = time.perf_counter() - begin
            rows = sum(value is not None for value in result.entities[0].fields[fields[0]])
            print(f"read {name}: {rows} of {len(result.ts)} points with a step of {result.step} s in {took:.3f} s")


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure the store with simulated disks. Clear the ARC before a read.")
    parser.add_argument("action", choices=("fill", "read"))
    parser.add_argument("path", type=Path)
    parser.add_argument("--disks", type=int, default=1200)
    parser.add_argument("--hours", type=float, default=24)
    parser.add_argument("--points", type=int, default=2880)
    args = parser.parse_args()
    if args.action == "fill":
        fill(args.path, args.disks, args.hours)
    else:
        read(args.path, args.points)


if __name__ == "__main__":
    main()
