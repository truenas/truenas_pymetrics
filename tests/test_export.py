from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

import pytest

from tests.machine import Machine
from tests.specs import T0, TEMPERATURE, sample
from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Sample
from truenas_pymetrics.export import BATCHES, ExporterThread
from truenas_pymetrics.exporters.spec import ExporterConfig, Rows
from truenas_pymetrics.sources import Reading


class Server:
    """An exporter that keeps the values of each entity by their time."""

    def __init__(self) -> None:
        self.values: dict[tuple[str, str], dict[int, tuple[int | None, ...]]] = {}
        self.sent: list[int] = []
        self.error: Exception | None = None
        self.release = threading.Event()
        self.release.set()

    def send(self, batch: Sequence[Rows]) -> None:
        self.release.wait(10)
        if self.error is not None:
            raise self.error
        self.sent.append(batch[0].ts - T0)
        for rows in batch:
            for key, row in rows.samples.items():
                self.values.setdefault((rows.collector.name, key), {})[rows.ts - T0] = row.values

    def totals(self, collector: str, key: str = "a") -> dict[int, int | None]:
        """Return the 64-bit total of each time. It is None in a row that was sent without its totals."""
        return {ts: values[0] for ts, values in self.values[collector, key].items()}


@pytest.fixture
def server() -> Server:
    return Server()


@pytest.fixture
def machine(path: Path) -> Machine:
    return Machine(path, T0 - 1)


def start(machine: Machine, server: Server, **settings: Any) -> ExporterThread:
    """Add an exporter to the daemon of the machine."""
    thread = ExporterThread(ExporterConfig(name="test", **settings), server)
    machine.daemon.exporters = [*machine.daemon.exporters, thread]
    return thread


def settle(thread: ExporterThread) -> None:
    """Wait until the thread has sent everything."""
    end = time.monotonic() + 5
    while thread.batches and time.monotonic() < end:
        time.sleep(0.0005)
    assert not thread.batches


def run(machine: Machine, seconds: int) -> None:
    """Let time go by, and give the exporters time to send each batch."""
    for _ in range(seconds // 5):
        machine.run(5)
        for thread in machine.daemon.exporters:
            settle(thread)


def test_a_batch_is_sent_at_each_interval(machine: Machine, server: Server) -> None:
    start(machine, server)
    run(machine, 605)
    assert server.sent == list(range(0, 601, 60))
    assert list(server.totals("fast")) == list(server.totals("medium")) == list(range(0, 601, 60))
    assert list(server.totals("slow")) == [0, 300, 600]


def test_a_collector_that_is_slower_than_the_exporter(machine: Machine, server: Server) -> None:
    start(machine, server, interval=15, collectors=("medium", "fast"))
    run(machine, 305)
    assert list(server.totals("fast")) == list(range(0, 301, 15))
    assert list(server.totals("medium")) == list(range(0, 301, 60))
    assert ("slow", "a") not in server.values


def test_the_first_totals_of_each_collector_are_not_sent(machine: Machine, server: Server) -> None:
    machine.sleep(32)
    start(machine, server, interval=5)
    run(machine, 605)
    # The start is between two rows of the slower collectors
    for collector, first, second in (("fast", 35, 40), ("medium", 60, 120), ("slow", 300, 600)):
        totals = server.totals(collector)
        assert list(totals)[:2] == [first, second]
        assert [ts for ts, total in totals.items() if total is None] == [first]


def test_a_failover_leaves_out_one_batch_of_totals(machine: Machine, server: Server) -> None:
    start(machine, server)
    run(machine, 125)
    machine.restart(kill=True, reboot=True, off=20)
    machine.offset = 10**9
    start(machine, server)
    run(machine, 180)
    totals = server.totals("fast")
    assert [ts for ts, total in totals.items() if total is None] == [0, 180]
    assert list(totals) == [0, 60, 120, 180, 240, 300]


def test_only_an_entity_that_started_again_is_left_out(machine: Machine, server: Server) -> None:
    start(machine, server, interval=10)
    run(machine, 60)
    machine.entities.remove("b")
    run(machine, 30)
    machine.entities += ["b", "c"]
    run(machine, 60)
    assert None not in list(server.totals("fast").values())[1:]
    missing = [[ts for ts, total in server.totals("fast", key).items() if total is None] for key in ("b", "c")]
    assert missing == [[0, 100], [100]]
    # A total that goes down is the same for all entities of this machine
    machine.offset -= 50_000
    run(machine, 30)
    assert [ts for ts, total in server.totals("fast").items() if total is None] == [0, 160]


def test_gauges_are_always_sent(server: Server) -> None:
    fields = (
        Field(name="total", kind="total", unit="", description=""),
        Field(name="gauge", kind="gauge", unit="", description=""),
    )
    mixed = CollectorSpec(name="mixed", interval=5, fields=fields, create=TEMPERATURE.create, reset_fields=("total",))
    thread = ExporterThread(ExporterConfig(name="test", interval=5), server)

    def put(ts: int, collector: CollectorSpec, samples: dict[str, Sample]) -> None:
        thread.put(T0 + ts, [Reading(collector=collector, samples=samples, time=float(ts), seconds=0.0)])
        settle(thread)

    put(0, TEMPERATURE, {"sda": sample(40)})
    put(5, TEMPERATURE, {"sda": sample(41), "sdb": sample(None)})
    assert server.values["disktemp", "sda"] == {0: (40,), 5: (41,)}
    for ts, total in enumerate((7, 8, 3, 4)):
        put(ts * 5, mixed, {"sda": sample(total, 10 + ts)})
    assert server.values["mixed", "sda"] == {0: (None, 10), 5: (8, 11), 10: (None, 12), 15: (4, 13)}


def test_a_short_total_that_starts_again(machine: Machine, server: Server) -> None:
    start(machine, server)
    machine.offset = 2**32 - round(machine.uptime * 100) - 10_000
    run(machine, 305)
    short = [values[1] for ts, values in server.values["fast", "a"].items() if ts > 0]
    assert [(new or 0) - (old or 0) for old, new in zip(short, short[1:])] == [6000] * 4


def test_a_server_that_fails_gets_the_last_10_batches_later(
    machine: Machine, server: Server, caplog: pytest.LogCaptureFixture
) -> None:
    thread = start(machine, server)
    run(machine, 125)
    server.error = OSError("no route")
    for _ in range(15):
        machine.run(60)
        time.sleep(0.002)
    assert len(thread.batches) == BATCHES
    server.error = None
    # The batches wait until the next one arrives
    machine.run(60)
    settle(thread)
    newest = server.sent[-1]
    assert server.sent == [0, 60, 120, *range(newest - (BATCHES - 1) * 60, newest + 1, 60)]
    assert newest == 120 + 16 * 60
    assert [record.getMessage() for record in caplog.records] == ["The exporter test failed: OSError: no route"]


def test_a_server_that_hangs_delays_nothing(machine: Machine, server: Server) -> None:
    thread = start(machine, server, interval=5)
    server.release.clear()
    begin = time.monotonic()
    machine.run(600)
    machine.daemon.stop()
    assert time.monotonic() - begin < 2
    assert machine.check_rates() > 200
    assert len(thread.batches) == BATCHES
    server.release.set()
    settle(thread)
    # The first batch was on its way, and the queue had the last ones
    assert server.sent == [0, *range(600 - (BATCHES - 1) * 5, 601, 5)]


def test_the_rows_are_sent_while_the_database_fails(
    machine: Machine, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    start(machine, server)

    def fail() -> None:
        raise sqlite3.OperationalError("disk I/O error")

    run(machine, 65)
    machine.daemon.stop()
    monkeypatch.setattr(machine.daemon, "open", fail)
    run(machine, 300)
    totals = server.totals("fast")
    assert list(totals) == list(range(0, 361, 60))
    assert None not in list(totals.values())[1:]
