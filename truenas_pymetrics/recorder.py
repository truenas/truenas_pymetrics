from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
import sqlite3

from truenas_pymetrics.clock import INTERVAL, STEP, Tick
from truenas_pymetrics.collectors.spec import CollectorSpec
from truenas_pymetrics.log import RepeatLog
from truenas_pymetrics.sources import Reading
from truenas_pymetrics.state import CollectorState
from truenas_pymetrics.store.retention import Limits, delete_old_rows
from truenas_pymetrics.store.schema import ALL_ENTITIES, is_damaged
from truenas_pymetrics.store.writer import Run, Writer

__all__ = ("COMMIT_SECONDS", "RETENTION_SECONDS", "Recorder")

COMMIT_SECONDS = 60
RETENTION_SECONDS = 300


class Recorder:
    """Records the readings in the database from the time when it is opened until it is closed.

    After an SQLite error, its state does not fit to the database any more, so the daemon makes a new object."""

    def __init__(
        self,
        path: Path,
        collectors: Iterable[CollectorSpec],
        limits: Limits,
        boot_id: str,
        boot_time: float,
        controller: str,
        log: RepeatLog,
    ) -> None:
        self.limits = limits
        self.boot_id = boot_id
        self.boot_time = round(boot_time)
        self.controller = controller
        self.log = log
        self.writer = Writer(path, collectors)
        self.states = {collector.name: CollectorState(collector) for collector in self.writer.collectors}
        self.last: int | None = None
        # The newest row from before the clock stepped back, while the new rows have not reached it
        self.overlap_end: int | None = None
        # The reset that the last commit wrote only because the next row is an old one
        self.marker: int | None = None

    def record(self, tick: Tick, readings: Iterable[Reading]) -> None:
        """Write the readings of a tick, and commit and clean up when this is due."""
        if self.last is None:
            self.start(tick.ts)
        elif tick.before_step is not None:
            self.clock_stepped(tick.before_step, tick.ts)
        if self.overlap_end is not None:
            # An old row that stays between two new ones would give a false rate
            for ts in (*tick.missed, tick.ts):
                self.writer.delete_tick(ts)
        for reading in readings:
            self.write(tick.ts, reading)
        before, self.last = self.last, tick.ts
        if self.overlap_end is not None and tick.ts >= self.overlap_end:
            self.overlap_end = None
        if before is None or before // COMMIT_SECONDS != tick.ts // COMMIT_SECONDS:
            self.commit()
            if before is None or before // RETENTION_SECONDS != tick.ts // RETENTION_SECONDS:
                self.clean_up(tick.ts)

    def start(self, ts: int) -> None:
        run = self.writer.last_run()
        newest = self.writer.newest_time()
        went_back = newest is not None and ts <= newest
        if run is not None:
            same_boot = run.boot_id == self.boot_id
            # Within one boot, another boot time means that the clock stepped since the last start
            if not same_boot or went_back or abs(run.boot_time - self.boot_time) > STEP + 1:
                self.add_reset(ts)
            if same_boot:
                for state in self.states.values():
                    state.restore(self.writer.newest_rows(state.collector))
        if went_back:
            self.overlap_end = newest
        self.writer.add_run(Run(ts=ts, boot_id=self.boot_id, boot_time=self.boot_time, controller=self.controller))

    def clock_stepped(self, before: int, ts: int) -> None:
        # After a step forward, the row after the last one can be from before an earlier step
        self.add_reset(before + INTERVAL)
        self.add_reset(ts)
        newest = self.writer.newest_time()
        self.overlap_end = newest if newest is not None and ts <= newest else None

    def write(self, ts: int, reading: Reading) -> None:
        name = reading.collector.name
        state = self.states[name]
        rows, resets = state.update(
            ts, reading.time, reading.samples, lambda key: self.writer.entity_id(name, key) is not None
        )
        self.writer.write(reading.collector, ts, rows, state.current_peaks())
        for key in resets:
            entity_id = self.writer.entity_id(name, key)
            assert entity_id is not None
            self.add_reset(ts, entity_id)

    def add_reset(self, ts: int, entity_id: int = ALL_ENTITIES) -> None:
        self.writer.add_reset(ts, entity_id)
        if (ts, entity_id) == (self.marker, ALL_ENTITIES):
            # The marker is now a reset for another reason, so it must stay
            self.marker = None

    def commit(self) -> None:
        """Commit the rows.

        While old rows follow the last new one, there is a reset between them. It is in each commit, because the daemon
        can be killed, and the clock can be right at the next start."""
        if self.marker is not None:
            self.writer.remove_reset(self.marker)
            self.marker = None
        if self.overlap_end is not None and self.last is not None:
            marker = self.last + INTERVAL
            if self.writer.add_reset(marker):
                self.marker = marker
        self.writer.commit()

    def clean_up(self, now: int) -> None:
        delete_old_rows(self.writer.db, self.writer.collectors, self.limits, now, self.log)
        try:
            self.writer.checkpoint()
        except sqlite3.Error as error:
            # The rows are committed and stay in the WAL
            if is_damaged(error):
                raise
            self.log.error("checkpoint", "Cannot run a checkpoint: %s", error)

    def close(self) -> None:
        try:
            self.commit()
        except BaseException:
            self.writer.abandon()
            raise
        self.writer.close()
