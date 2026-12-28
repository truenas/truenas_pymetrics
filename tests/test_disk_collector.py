from __future__ import annotations

from pathlib import Path

import pytest

from truenas_pymetrics.collectors import Options, Sample
from truenas_pymetrics.collectors.disk import DISK, FIELDS, DiskCollector
from truenas_pymetrics.disks import DiskKeys

REAL = """\
   8     144 sdj 152079 14 7944099 195832 10708 49 927048 9907 0 44584 208918 0 0 0 0 1468 3177
   8     145 sdj1 84 0 6072 28 0 0 0 0 0 40 28 0 0 0 0 0 0
   8       0 sda 83 0 10264 30 0 0 0 0 2 32 30 5 6 7 8 0 0
   7       1 loop1 14 0 34 0 0 0 0 0 0 2 0 0 0 0 0 0 0
"""


class FakeKeys(DiskKeys):
    """The keys of simulated disks. A refresh takes over the disks that the system has at that time."""

    def __init__(self, system: dict[str, str]) -> None:
        super().__init__()
        self.system = system
        self.known: dict[str, str] = {}
        self.count = 0

    def refresh(self) -> None:
        self.count += 1
        self.known = dict(self.system)

    def wait(self, seconds: float) -> None:
        pass

    def current(self) -> dict[str, str]:
        return dict(self.known)


class Bench:
    def __init__(self, path: Path, system: dict[str, str]) -> None:
        self.path = path / "diskstats"
        self.system = system
        self.keys = FakeKeys(system)
        self.collector = DiskCollector(Options(disks=self.keys), self.path)

    def read(self, reads: dict[str, int]) -> dict[str, tuple[str, int | None]]:
        """Read disks with the given counts and return the name and the count for each key."""
        lines = [f"8 0 {name} {' '.join([str(count)] * 17)}" for name, count in reads.items()]
        self.path.write_text("\n".join(lines) + "\n")
        self.collector.close()
        self.collector.open()
        return {key: (sample.name, sample.values[0]) for key, sample in self.collector.read().items()}


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    now = [1000.0]
    monkeypatch.setattr("truenas_pymetrics.collectors.disk.time.monotonic", lambda: now[0])
    return now


def test_sectors_become_bytes_and_the_rest_is_from_the_kernel(tmp_path: Path) -> None:
    path = tmp_path / "diskstats"
    path.write_text(REAL)
    collector = DiskCollector(Options(disks=FakeKeys({"sda": "A", "sdj": "J"})), path)
    collector.open()
    expected = {
        "A": Sample(name="sda", values=(83, 0, 10264 * 512, 30, 0, 0, 0, 0, 2, 32, 30, 5, 6, 7 * 512, 8, 0, 0)),
        "J": Sample(
            name="sdj",
            values=(
                *(152079, 14, 7944099 * 512, 195832, 10708, 49, 927048 * 512, 9907, 0, 44584, 208918),
                *(0, 0, 0, 0, 1468, 3177),
            ),
        ),
    }
    assert collector.read() == expected
    assert collector.read() == expected
    collector.close()
    assert len(FIELDS) == 17
    assert sum(field.bits32 for field in FIELDS) == 6
    assert len(DISK.reset_fields) == 10


def test_an_older_kernel_has_fewer_fields(tmp_path: Path) -> None:
    path = tmp_path / "diskstats"
    path.write_text("8 0 sda 1 2 3 4 5 6 7 8 9 10 11\n")
    collector = DiskCollector(Options(disks=FakeKeys({"sda": "A"})), path)
    collector.open()
    assert collector.read()["A"].values == (1, 2, 3 * 512, 4, 5, 6, 7 * 512, 8, 9, 10, 11, *[None] * 6)
    collector.close()


def test_identities_are_read_only_after_a_change(tmp_path: Path, clock: list[float]) -> None:
    bench = Bench(tmp_path, {"sda": "A"})
    assert bench.read({"sda": 10}) == {"A": ("sda", 10)}
    bench.read({"sda": 11})
    assert bench.keys.count == 1
    # udev can be later than the kernel, so there is one more read after a minute
    clock[0] += 60
    bench.read({"sda": 12})
    clock[0] += 600
    bench.read({"sda": 13})
    assert bench.keys.count == 2


def test_a_new_disk_and_a_removed_disk(tmp_path: Path, clock: list[float]) -> None:
    bench = Bench(tmp_path, {"sda": "A"})
    bench.read({"sda": 10})
    bench.system["sdb"] = "B"
    assert bench.read({"sda": 11, "sdb": 1}) == {"A": ("sda", 11), "B": ("sdb", 1)}
    del bench.system["sda"]
    assert bench.read({"sdb": 2}) == {"B": ("sdb", 2)}


def test_a_swap_with_the_same_name_drops_one_row(tmp_path: Path, clock: list[float]) -> None:
    bench = Bench(tmp_path, {"sda": "OLD", "sdb": "B"})
    bench.read({"sda": 1000, "sdb": 5})
    bench.system["sda"] = "NEW"
    assert bench.read({"sda": 3, "sdb": 6}) == {"B": ("sdb", 6)}
    assert bench.read({"sda": 4, "sdb": 7}) == {"NEW": ("sda", 4), "B": ("sdb", 7)}


def test_the_first_counts_are_from_after_the_wait_for_the_keys(tmp_path: Path) -> None:
    bench = Bench(tmp_path, {"sda": "A"})

    class SlowKeys(FakeKeys):
        def wait(self, seconds: float) -> None:
            bench.path.write_text(bench.path.read_text().replace("100", "200"))

    bench.collector.disks = SlowKeys(bench.system)
    assert bench.read({"sda": 100}) == {"A": ("sda", 200)}
    assert bench.read({"sda": 300}) == {"A": ("sda", 300)}


def test_1200_disks(tmp_path: Path, clock: list[float]) -> None:
    names = [f"sd{number}" for number in range(1200)]
    bench = Bench(tmp_path, {name: name.upper() for name in names})
    assert len(bench.read({name: number for number, name in enumerate(names)})) == 1200
    assert bench.keys.count == 1
