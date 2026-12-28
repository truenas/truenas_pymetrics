from __future__ import annotations

from dataclasses import dataclass
import queue
import threading
import time

from truenas_pymetrics.collectors.spec import CollectorSpec, Options, Sample

__all__ = ("EARLY", "EarlySource", "Reading", "Source", "ThreadSource")

# How many seconds before its row an early read starts
EARLY = 60


@dataclass(frozen=True, slots=True, kw_only=True)
class Reading:
    """The answer of a collector. time is the monotonic time of the read, and seconds is how long it took."""

    collector: CollectorSpec
    samples: dict[str, Sample]
    time: float
    seconds: float


class Source:
    """Reads a collector. After an error it closes the collector, and the next read opens it again."""

    def __init__(self, spec: CollectorSpec, options: Options) -> None:
        self.spec = spec
        self.collector = spec.create(options)
        self.is_open = False

    def read(self) -> Reading:
        begin = time.monotonic()
        try:
            if not self.is_open:
                self.collector.open()
                self.is_open = True
            samples = self.collector.read()
        except BaseException:
            self.close()
            raise
        now = time.monotonic()
        return Reading(collector=self.spec, samples=samples, time=now, seconds=now - begin)

    def close(self) -> None:
        self.is_open = False
        self.collector.close()


class ThreadSource:
    """Reads a collector in its own thread, so that a read that hangs does not stop the others."""

    def __init__(self, source: Source) -> None:
        self.source = source
        self.spec = source.spec
        self.requests: queue.SimpleQueue[int] = queue.SimpleQueue()
        self.answers: queue.SimpleQueue[tuple[int, Reading | Exception]] = queue.SimpleQueue()
        self.asked = 0
        self.answered = 0
        threading.Thread(target=self.run, name=self.spec.name, daemon=True).start()

    def run(self) -> None:
        while True:
            number = self.requests.get()
            answer: Reading | Exception
            try:
                answer = self.source.read()
            except Exception as error:
                answer = error
            self.answers.put((number, answer))

    def ask(self) -> bool:
        """Start a read. Return False while an earlier one has not ended. Its late answer is thrown away."""
        while not self.answers.empty():
            self.answered = self.answers.get()[0]
        if self.answered != self.asked:
            return False
        self.asked += 1
        self.requests.put(self.asked)
        return True

    def answer(self, seconds: float) -> Reading | None:
        """Return the answer to the last ask(), or None when there is none in the given time."""
        try:
            self.answered, answer = self.answers.get(timeout=max(0.0, seconds))
        except queue.Empty:
            return None
        if isinstance(answer, Exception):
            raise answer
        return answer


class EarlySource(ThreadSource):
    """Reads a collector in its own thread before its row is due, so that no tick waits for a slow read."""

    def __init__(self, source: Source) -> None:
        super().__init__(source)
        # The time of the row that the last read is for
        self.row: int | None = None

    def prepare(self, ts: int) -> None:
        """Start the read for the next row, unless the row is not due soon or an earlier read has not ended."""
        row = (ts // self.spec.interval + 1) * self.spec.interval
        if row != self.row and row - ts <= EARLY and self.ask():
            self.row = row
