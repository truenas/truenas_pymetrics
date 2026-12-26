from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import threading
import time

__all__ = ("INTERVAL", "LATE", "STEP", "Tick", "TickClock")

INTERVAL = 5
# A tick that starts later than this is skipped
LATE = 1.0
# The clock stepped when it disagrees with the monotonic clock by more than this
STEP = 1.0


@dataclass(frozen=True, slots=True, kw_only=True)
class Tick:
    """A multiple of 5 seconds at which the collectors are read.

    before_step is the last tick before the clock stepped, if it stepped since then. missed has the ticks since the
    last one that did not run, and is empty after a step."""

    ts: int
    missed: range = range(0)
    before_step: int | None = None


class TickClock:
    def __init__(
        self,
        stop: threading.Event,
        wall: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.stop = stop
        self.wall = wall
        self.monotonic = monotonic
        self.last: int | None = None
        # The difference between the two clocks at the last tick, which is the time of the boot
        self.offset = wall() - monotonic()

    def next(self) -> Tick | None:
        """Wait for the next tick and return it, or None when the daemon must stop."""
        # The clock can step while the last tick runs. A wait for a time from before the step could take days.
        stepped = self.has_stepped()
        planned = self.plan(stepped)
        while not self.stop.wait(max(0.0, planned - self.wall())):
            now = self.wall()
            if self.has_stepped():
                stepped = True
                planned = self.plan(stepped)
            elif now - planned > LATE:
                planned = self.plan(stepped)
            elif now >= planned:
                self.offset = self.wall() - self.monotonic()
                last, self.last = self.last, planned
                if last is None:
                    return Tick(ts=planned)
                if stepped:
                    return Tick(ts=planned, before_step=last)
                return Tick(ts=planned, missed=range(last + INTERVAL, planned, INTERVAL))
        return None

    def has_stepped(self) -> bool:
        offset = self.wall() - self.monotonic()
        if abs(offset - self.offset) <= STEP:
            return False
        self.offset = offset
        return True

    def plan(self, stepped: bool) -> int:
        planned = (int(self.wall()) // INTERVAL + 1) * INTERVAL
        if self.last is not None and not stepped:
            # A clock that went back a little must not give the same tick two times
            planned = max(planned, self.last + INTERVAL)
        return planned
