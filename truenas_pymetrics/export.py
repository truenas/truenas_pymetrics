from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import replace
import logging
import threading

from truenas_pymetrics.exporters.spec import Exporter, ExporterConfig, Rows
from truenas_pymetrics.log import RepeatLog
from truenas_pymetrics.sources import Reading
from truenas_pymetrics.state import CollectorState

__all__ = ("BATCHES", "ExporterThread", "logger")

logger = logging.getLogger(__name__)

# How many batches wait for a server that does not answer
BATCHES = 10


class ExporterThread:
    """Gives the rows of the main thread to an exporter in its own thread, so that no tick waits for a server.

    It has its own state of the collectors, so it also works while the database does not."""

    def __init__(self, config: ExporterConfig, exporter: Exporter) -> None:
        self.config = config
        self.exporter = exporter
        self.log = RepeatLog(logger)
        self.states: dict[str, CollectorState] = {}
        self.lock = threading.Lock()
        self.batches: deque[tuple[Rows, ...]] = deque(maxlen=BATCHES)
        self.arrived = threading.Event()
        threading.Thread(target=self.run, name=config.name, daemon=True).start()

    def put(self, ts: int, readings: Iterable[Reading]) -> None:
        """Add the rows of a tick to the queue when they are due. A full queue drops its oldest batch."""
        if ts % self.config.interval:
            return
        wanted = self.config.collectors
        batch = tuple(self.rows(ts, reading) for reading in readings if not wanted or reading.collector.name in wanted)
        if batch:
            with self.lock:
                self.batches.append(batch)
            self.arrived.set()

    def rows(self, ts: int, reading: Reading) -> Rows:
        """Return the rows to send.

        Totals that started again are left out one time. The other system then has a gap and does not draw the
        difference between the totals of two controllers."""
        collector = reading.collector
        state = self.states.setdefault(collector.name, CollectorState(collector))
        first = state.fresh
        samples, resets = state.update(ts, reading.time, reading.samples, lambda key: True)
        gauges = [field.kind == "gauge" for field in collector.fields]
        for key in samples if first else resets:
            values = tuple(value if gauge else None for value, gauge in zip(samples[key].values, gauges, strict=True))
            samples[key] = replace(samples[key], values=values)
        return Rows(ts=ts, collector=collector, samples=samples)

    def run(self) -> None:
        while True:
            self.arrived.wait()
            self.arrived.clear()
            self.send_all()

    def send_all(self) -> None:
        """Send the batches that wait. After an error they stay in the queue until the next one arrives."""
        while self.batches:
            batch = self.batches[0]
            try:
                self.exporter.send(batch)
            except Exception as error:
                self.log.error("send", "The exporter %s failed: %s: %s", self.config.name, type(error).__name__, error)
                return
            with self.lock:
                # The main thread can have dropped it
                if self.batches[0] is batch:
                    self.batches.popleft()
