from __future__ import annotations

from collections import deque
from collections.abc import Iterable
import threading
import time

from truenas_pydisk.info import read_temperature

from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Options, Sample

__all__ = ("DISK_TEMPERATURE", "FIELDS", "LIMIT", "READS", "SLOW", "THREADS", "DiskTemperatureCollector")

FIELDS = (Field(name="temperature", kind="gauge", unit="1/1000 °C", description="Temperature of the disk"),)

# How many disks are read at the same time
READS = 8
# After this many seconds a read makes room for another one, so that disks that hang do not stop the others
SLOW = 2.0
# How many threads there can be, with the ones that wait for a disk that hangs
THREADS = 128
# How many seconds all reads together can take. The daemon starts them 1 minute before the row is due.
LIMIT = 50.0


class DiskTemperatureCollector:
    """Reads the temperatures of the disks that the disk collector has found.

    Each read is a command to the disk, and a disk that does not answer can block it for a minute or more."""

    def __init__(self, options: Options) -> None:
        self.disks = options.disks
        self.ended = threading.Condition()
        # The start of each read that has not ended. A second read of a disk that hangs would only hang too.
        self.running: dict[str, float] = {}

    def open(self) -> None: ...

    def close(self) -> None: ...

    def read(self) -> dict[str, Sample]:
        keys = self.disks.current()
        answers = self.read_disks(keys)
        after = self.disks.current()
        # When a disk changes during the read, its temperature can be from the old one
        return {
            keys[name]: Sample(name=name, values=(value,))
            for name, value in answers.items()
            if after.get(name) == keys[name]
        }

    def read_disks(self, names: Iterable[str]) -> dict[str, int | None]:
        """Return the temperatures of the disks that answer in time."""
        answers: dict[str, int | None] = {}
        end = time.monotonic() + LIMIT
        with self.ended:
            waiting = deque(name for name in names if name not in self.running)
            wanted = len(waiting)
            while len(answers) < wanted and (now := time.monotonic()) < end:
                recent = [start for start in self.running.values() if now - start < SLOW]
                while waiting and len(recent) < READS and len(self.running) < THREADS:
                    name = waiting.popleft()
                    self.running[name] = now
                    recent.append(now)
                    threading.Thread(
                        target=self.read_disk, args=(name, answers), name=f"temperature-{name}", daemon=True
                    ).start()
                self.ended.wait(min([end, *(start + SLOW for start in recent)]) - now)
            # A late answer must not change the result
            return dict(answers)

    def read_disk(self, name: str, answers: dict[str, int | None]) -> None:
        value = None
        try:
            celsius = read_temperature(name).current
            value = None if celsius is None else round(celsius * 1000)
        finally:
            with self.ended:
                del self.running[name]
                answers[name] = value
                self.ended.notify()


DISK_TEMPERATURE = CollectorSpec(
    name="disk_temperature", interval=300, fields=FIELDS, create=DiskTemperatureCollector, runs_in="early"
)
