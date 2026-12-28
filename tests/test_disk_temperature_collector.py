from __future__ import annotations

from collections.abc import Callable, Iterator
import threading
import time

import pytest
from truenas_pydisk.info import Temperature

from tests.test_disk_collector import FakeKeys
from truenas_pymetrics.collectors import Options, Sample, disk_temperature
from truenas_pymetrics.collectors.disk_temperature import DiskTemperatureCollector


class Disks:
    """Simulated disks. The ones in hangs do not answer until the end of the test."""

    def __init__(self, count: int) -> None:
        self.keys = FakeKeys({f"sd{number}": f"KEY{number}" for number in range(count)})
        self.keys.refresh()
        self.collector = DiskTemperatureCollector(Options(disks=self.keys))
        self.release = threading.Event()
        self.lock = threading.Lock()
        self.hangs: set[str] = set()
        self.hook: Callable[[str], object] = lambda name: None
        self.reads: list[str] = []
        self.busy = 0
        self.most = 0

    def read_temperature(self, name: str) -> Temperature:
        with self.lock:
            self.reads.append(name)
            self.busy += 1
            self.most = max(self.most, self.busy)
        self.hook(name)
        if name in self.hangs:
            self.release.wait(20)
        with self.lock:
            self.busy -= 1
        return Temperature(current=float(name[2:]) + 0.5, critical=None)


@pytest.fixture
def disks(monkeypatch: pytest.MonkeyPatch) -> Iterator[Disks]:
    disks = Disks(100)
    monkeypatch.setattr(disk_temperature, "read_temperature", disks.read_temperature)
    monkeypatch.setattr(disk_temperature, "SLOW", 0.05)
    monkeypatch.setattr(disk_temperature, "LIMIT", 1.0)
    yield disks
    disks.release.set()


def test_the_values_are_in_thousandths_of_a_degree(disks: Disks, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(disk_temperature, "SLOW", 5.0)
    disks.hook = lambda name: time.sleep(0.002)
    samples = disks.collector.read()
    assert samples == {f"KEY{n}": Sample(name=f"sd{n}", values=(n * 1000 + 500,)) for n in range(100)}
    assert sorted(disks.reads) == sorted(disks.keys.current())
    assert 1 < disks.most <= 8


def test_a_disk_without_a_sensor(disks: Disks, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(disk_temperature, "read_temperature", lambda name: Temperature(current=None, critical=None))
    assert disks.collector.read()["KEY3"] == Sample(name="sd3", values=(None,))


def test_20_disks_that_hang_do_not_stop_the_others(disks: Disks) -> None:
    disks.hangs = {f"sd{number}" for number in range(20)}
    begin = time.monotonic()
    samples = disks.collector.read()
    assert 1 <= time.monotonic() - begin < 1.5
    assert samples.keys() == {f"KEY{number}" for number in range(20, 100)}
    # The next read leaves out the disks that have still not answered, so it does not wait for them
    begin = time.monotonic()
    assert disks.collector.read().keys() == samples.keys()
    assert time.monotonic() - begin < 0.5
    assert len(disks.reads) == 180

    disks.hangs = set()
    disks.release.set()
    while disks.collector.running:
        time.sleep(0.001)
    assert len(disks.collector.read()) == 100


def test_the_number_of_threads_has_a_limit(disks: Disks, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(disk_temperature, "SLOW", 0.01)
    monkeypatch.setattr(disk_temperature, "THREADS", 20)
    disks.hangs = {f"sd{number}" for number in range(100)}
    assert disks.collector.read() == {}
    assert len(disks.reads) == len(disks.collector.running) == 20


def test_a_late_answer_does_not_change_the_result(disks: Disks) -> None:
    disks.hangs = {"sd0"}
    answers = disks.collector.read_disks(["sd0", "sd1"])
    disks.release.set()
    while disks.collector.running:
        time.sleep(0.001)
    assert answers == {"sd1": 1500}


def test_a_disk_that_changes_during_the_read_has_no_row(disks: Disks) -> None:
    def swap(name: str) -> None:
        if name == "sd5":
            disks.keys.system |= {"sd3": "NEW"}
            disks.keys.system.pop("sd4")
            disks.keys.refresh()

    disks.hook = swap
    assert disks.collector.read().keys() == {f"KEY{number}" for number in range(100)} - {"KEY3", "KEY4"}


def test_1200_disks(monkeypatch: pytest.MonkeyPatch) -> None:
    disks = Disks(1200)
    monkeypatch.setattr(disk_temperature, "read_temperature", disks.read_temperature)
    assert len(disks.collector.read()) == 1200
