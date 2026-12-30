from __future__ import annotations

from collections.abc import Sequence
import faulthandler
import logging
import os
from pathlib import Path
import signal
import sqlite3
import sys
import threading
import time

from truenas_pymetrics.clock import Tick, TickClock
from truenas_pymetrics.collectors import COLLECTORS, CollectorSpec, Options
from truenas_pymetrics.config import DATABASE_PATH, Config, ConfigError, load_config
from truenas_pymetrics.export import ExporterThread
from truenas_pymetrics.exporters import create_exporter
from truenas_pymetrics.log import RepeatLog
from truenas_pymetrics.notify import notify
from truenas_pymetrics.recorder import Recorder
from truenas_pymetrics.sources import EarlySource, Reading, Source, ThreadSource
from truenas_pymetrics.store.retention import Limits
from truenas_pymetrics.store.schema import is_damaged

__all__ = ("BOOT_ID", "HANG_SECONDS", "THREAD_WAIT", "Daemon", "logger", "main")

logger = logging.getLogger(__name__)

BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
# How long a tick waits for the collectors that have their own thread
THREAD_WAIT = 1.0
HANG_SECONDS = 60


class Daemon:
    def __init__(
        self,
        config: Config,
        path: Path,
        boot_id: str,
        clock: TickClock,
        collectors: Sequence[CollectorSpec] = COLLECTORS,
    ) -> None:
        self.config = config
        self.path = path
        self.boot_id = boot_id
        self.clock = clock
        self.collectors = tuple(collectors)
        self.log = RepeatLog(logger)
        options = Options(
            ignore_interfaces=frozenset(config.ignore_interfaces),
            ups_host=config.ups_host,
            ups_port=config.ups_port,
            ups_identifier=config.ups_identifier,
        )
        self.sources = [Source(spec, options) for spec in self.collectors if spec.runs_in == "main"]
        self.threads = [ThreadSource(Source(spec, options)) for spec in self.collectors if spec.runs_in == "thread"]
        self.early = [EarlySource(Source(spec, options)) for spec in self.collectors if spec.runs_in == "early"]
        self.exporters = [ExporterThread(exporter, create_exporter(exporter)) for exporter in config.exporters]
        self.recorder: Recorder | None = None
        self.error: str | None = None
        self.skipped = 0
        # The slowest collector of the last tick and of the last minute
        self.slowest = ("", 0.0)
        self.slowest_of_minute = ("", 0.0)
        self.minute: int | None = None

    def run(self) -> None:
        while (tick := self.clock.next()) is not None:
            # Each call replaces the one before, so the stacks are written only when a tick hangs
            faulthandler.dump_traceback_later(HANG_SECONDS)
            self.tick(tick)
        faulthandler.cancel_dump_traceback_later()
        self.stop()

    def tick(self, tick: Tick) -> None:
        if tick.missed:
            self.skipped += len(tick.missed)
            logger.warning(
                "Skipped %d ticks. The slowest collector was %s with %.2f s", len(tick.missed), *self.slowest
            )
        readings = self.read(tick.ts)
        for exporter in self.exporters:
            exporter.put(tick.ts, readings)
        try:
            if self.recorder is None:
                self.recorder = self.open()
            self.recorder.record(tick, readings)
            self.error = None
        except sqlite3.Error as error:
            self.database_failed(error)
        if self.minute != tick.ts // 60:
            self.minute = tick.ts // 60
            self.report(tick.ts)

    def read(self, ts: int) -> list[Reading]:
        """Read each collector that is due one time."""
        asked = [thread for thread in self.threads if ts % thread.spec.interval == 0 and thread.ask()]
        end = time.monotonic() + THREAD_WAIT
        readings = []
        for source in self.sources:
            if ts % source.spec.interval == 0:
                try:
                    readings.append(source.read())
                except Exception as error:
                    self.collector_failed(source.spec, error)
        for thread in asked:
            readings += self.answer(thread, end - time.monotonic())
        slowest = max(readings, key=lambda reading: reading.seconds, default=None)
        if slowest is not None:
            self.slowest = slowest.collector.name, slowest.seconds
            if self.slowest[1] >= self.slowest_of_minute[1]:
                self.slowest_of_minute = self.slowest
        # These are not among the slowest collectors, because no tick waits for them
        for early in self.early:
            if early.row == ts:
                readings += self.answer(early, 0)
            early.prepare(ts)
        return readings

    def answer(self, thread: ThreadSource, seconds: float) -> list[Reading]:
        """Return the answer of a collector with its own thread, or nothing when there is none in the given time."""
        try:
            reading = thread.answer(seconds)
        except Exception as error:
            self.collector_failed(thread.spec, error)
            return []
        if reading is None:
            self.log.error((thread.spec.name, "late"), "The collector %s does not answer", thread.spec.name)
            return []
        return [reading]

    def open(self) -> Recorder:
        limits = Limits(
            fine_days=self.config.keep_fine_days,
            five_minute_days=self.config.keep_5m_days,
            hour_days=self.config.keep_1h_days,
        )
        return Recorder(
            self.path, self.collectors, limits, self.boot_id, self.clock.offset, self.config.controller, self.log
        )

    def collector_failed(self, spec: CollectorSpec, error: Exception) -> None:
        self.log.error(spec.name, "The collector %s failed: %s: %s", spec.name, type(error).__name__, error)

    def database_failed(self, error: sqlite3.Error) -> None:
        """Forget the open transaction. The next tick opens the database again."""
        self.error = str(error)
        recorder, self.recorder = self.recorder, None
        if recorder is not None:
            recorder.writer.abandon()
        if is_damaged(error):
            logger.error("The database is damaged and starts again without data: %s", error)
            # A new database fails when a reader still has the old -shm file open, so all three files must go
            for suffix in ("", "-wal", "-shm"):
                Path(f"{self.path}{suffix}").unlink(missing_ok=True)
        else:
            self.log.error("database", "Cannot write to the database: %s", error)

    def report(self, ts: int) -> None:
        """Send a line to systemd that systemctl status shows."""
        name, seconds = self.slowest_of_minute
        self.slowest_of_minute = ("", 0.0)
        parts = [
            f"Last tick at {time.strftime('%H:%M:%S', time.localtime(ts))}",
            f"{self.skipped} ticks skipped",
            f"slowest collector {name or 'none'} {seconds * 1000:.0f} ms",
        ]
        if self.error is not None:
            parts.append(f"database error: {self.error}")
        else:
            parts.append(f"database {self.path.stat().st_size / 1e6:.0f} MB")
        notify(f"STATUS={', '.join(parts)}")

    def stop(self) -> None:
        if self.recorder is not None:
            try:
                self.recorder.close()
            except sqlite3.Error as error:
                logger.error("Cannot write the last rows: %s", error)
            self.recorder = None
        for source in self.sources:
            source.close()


def main() -> int:
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        config = load_config()
    except ConfigError as error:
        logger.error("%s", error)
        return 1
    # A check for ZFS is not enough, because /var is also ZFS on the boot pool
    if not os.path.ismount(DATABASE_PATH.parent):
        logger.error("%s is not mounted", DATABASE_PATH.parent)
        return 1
    stop = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stop.set())
    daemon = Daemon(config, DATABASE_PATH, BOOT_ID.read_text().strip(), TickClock(stop))
    # The database opens at the first tick. This can take long after a crash, and a failover waits for the start.
    notify("READY=1")
    daemon.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
