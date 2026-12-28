from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path
import threading
from typing import Literal

from truenas_pymetrics.clock import TickClock
from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Options, Peak, Sample
from truenas_pymetrics.config import Config
from truenas_pymetrics.daemon import Daemon
from truenas_pymetrics.rates import field_rate, rate
from truenas_pymetrics.store.reader import Reader

# The kernel counts this many units each second for each entity
SPEED = 100
FIELDS = (
    Field(name="total", kind="total", unit="", description=""),
    Field(name="short", kind="total", unit="", description="", bits32=True),
)


INTERVALS: tuple[tuple[str, Literal[5, 60, 300]], ...] = (("fast", 5), ("medium", 60), ("slow", 300))


class SimulatedStop(threading.Event):
    """Lets time go by in place of a wait."""

    def __init__(self, machine: Machine) -> None:
        super().__init__()
        self.machine = machine

    def wait(self, timeout: float | None = None) -> bool:
        assert timeout is not None
        self.machine.sleep(max(timeout, 0.001))
        return self.is_set()


class CountingCollector:
    """Its totals go up with the uptime of the machine."""

    def __init__(self, machine: Machine, name: str) -> None:
        self.machine = machine
        self.name = name

    def open(self) -> None: ...

    def close(self) -> None: ...

    def read(self) -> dict[str, Sample]:
        hook = self.machine.hooks.get(self.name)
        if hook is not None:
            hook()
        total = round(self.machine.uptime * SPEED) + self.machine.offset
        return {key: Sample(name=key, values=(total, total % 2**32)) for key in self.machine.entities}


class Machine:
    """A simulated system with a clock that can be wrong."""

    def __init__(self, path: Path, wall: float) -> None:
        self.path = path
        self.wall = wall
        self.uptime = 1000.0
        self.boots = 1
        self.offset = 0
        self.entities = ["a", "b"]
        self.hooks: dict[str, Callable[[], object]] = {}
        self.specs = tuple(
            CollectorSpec(
                name=name,
                interval=interval,
                fields=FIELDS,
                create=self.creator(name),
                peaks=(Peak(name="peak", unit="", description="", rate=partial(field_rate, 0)),),
                reset_fields=("total",),
            )
            for name, interval in INTERVALS
        )
        self.daemon = self.start()

    def creator(self, name: str) -> Callable[[Options], CountingCollector]:
        return lambda options: CountingCollector(self, name)

    def sleep(self, seconds: float) -> None:
        self.wall += seconds
        self.uptime += seconds

    def start(self) -> Daemon:
        self.stop_event = SimulatedStop(self)
        clock = TickClock(self.stop_event, lambda: self.wall, lambda: self.uptime)
        return Daemon(Config(controller="A"), self.path, f"boot {self.boots}", clock, self.specs)

    def run(self, seconds: float) -> None:
        end = self.uptime + seconds
        while self.uptime < end:
            tick = self.daemon.clock.next()
            assert tick is not None
            self.daemon.tick(tick)

    def restart(self, kill: bool = False, reboot: bool = False, off: float = 2, wall_change: float = 0) -> None:
        """Stop the daemon and start it again. A kill loses what is not committed."""
        if not kill:
            self.daemon.stop()
        elif self.daemon.recorder is not None:
            self.daemon.recorder.writer.abandon()
        self.sleep(off)
        self.wall += wall_change
        if reboot:
            self.boots += 1
            self.uptime = 20.0
        self.daemon = self.start()

    def rates(self, collector: int = 0, field: str = "total") -> dict[str, list[tuple[int, float]]]:
        """Return each rate that a client can draw from the complete history of a collector."""
        spec = self.specs[collector]
        result = {}
        with Reader(self.path) as reader:
            table = f"{spec.name}_{ {5: '5s', 60: '1m', 300: '5m'}[spec.interval] }"
            first, last = reader.select(f"SELECT MIN(ts), MAX(ts) FROM {table}")[0]
            if first is None:
                return {}
            query = reader.query(spec, [field], first, last, (last - first) // spec.interval + 2)
        for series in query.entities:
            points = [(ts, value) for ts, value in zip(query.ts, series.fields[field]) if value is not None]
            pairs = zip(points, points[1:])
            found = [(ts2, rate(value1, value2, ts1, ts2, series.resets)) for (ts1, value1), (ts2, value2) in pairs]
            result[series.key] = [(ts, value) for ts, value in found if value is not None]
        return result

    def check_rates(self) -> int:
        """Check that no rate is false and return how many there are."""
        count = 0
        for collector in range(len(self.specs)):
            for key, rates in self.rates(collector).items():
                wrong = [(ts, value) for ts, value in rates if abs(value - SPEED) > SPEED * 0.01]
                assert not wrong, (self.specs[collector].name, key, wrong[:5])
                count += len(rates)
        return count
