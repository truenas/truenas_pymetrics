from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from truenas_pymetrics.collectors import CollectorSpec, Options, Sample, pool_io
from truenas_pymetrics.collectors.pool_io import FIELDS, HISTOGRAMS, POOL_IO, VDEV_IO
from truenas_pymetrics.state import CollectorState

NAMES = [field.name for field in FIELDS]
UUID = "75e2007d-f44b-493f-951d-7605bc9f7bc5"


@dataclass
class Stats:
    ops_read: int = 10
    ops_write: int = 20
    bytes_read: int = 40960
    bytes_write: int = 81920
    allocated: int = 1000
    space: int = 4000
    fragmentation: int | None = 5


def histograms() -> dict[str, int | list[int]]:
    """Each bucket has its own number as the count."""
    return {"vdev_async_w_active_queue": 1, **{source: list(range(37)) for source, _ in HISTOGRAMS.values()}}


@dataclass
class Vdev:
    name: str
    guid: int
    children: tuple[Vdev, ...] | None = None
    path: str | None = None
    stats: Stats = field(default_factory=Stats)
    stats_ex: dict[str, int | list[int]] | None = field(default_factory=histograms)


@dataclass
class Support:
    cache: tuple[Vdev, ...] = ()
    log: tuple[Vdev, ...] = ()
    special: tuple[Vdev, ...] = ()
    dedup: tuple[Vdev, ...] = ()


@dataclass
class Pool:
    """Stands for the pool and for the answer of its iostat()."""

    name: str
    guid: int
    storage_vdevs: tuple[Vdev, ...]
    support_vdevs: Support = field(default_factory=Support)
    # ZFS always has 0 for the fragmentation of a pool
    stats: Stats = field(default_factory=lambda: Stats(fragmentation=0))
    stats_ex: dict[str, int | list[int]] | None = field(default_factory=histograms)
    exported: bool = False

    def iostat(self, *, extended: bool) -> Pool:
        assert extended
        if self.exported:
            raise FileNotFoundError(self.name)
        return self


class FakeZFS:
    def __init__(self, pools: list[Pool]) -> None:
        self.pools = pools

    def iter_pools[State](self, *, callback: Callable[[Pool, State], bool], state: State) -> None:
        for pool in self.pools:
            assert callback(pool, state)


@pytest.fixture
def pools(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[Pool]:
    raidz = Vdev("raidz1-0", 11, children=(Vdev("a", 113), Vdev("b", 112), Vdev("c", 111)))
    replacing = Vdev("replacing-1", 122, children=(Vdev("d", 1221), Vdev("e", 1222)))
    mirror = Vdev("mirror-1", 12, children=(Vdev("f", 121), replacing))
    support = Support(
        special=(Vdev("mirror-2", 13, children=(Vdev("g", 131), Vdev("h", 132))),),
        dedup=(Vdev("mirror-3", 14, children=(Vdev("i", 141), Vdev("j", 142))),),
        log=(Vdev(UUID, 15, path=str(tmp_path / "by-partuuid" / UUID)),),
        cache=(Vdev("nvme0n1", 16),),
    )
    pools = [
        Pool("boot-pool", 2, (Vdev("sda3", 21, path=str(tmp_path / "dev" / "sda3")),)),
        Pool("tank", 1, (raidz, mirror), support),
    ]
    monkeypatch.setattr(pool_io, "open_handle", lambda: FakeZFS(pools))

    # sdb1 is the first partition of sdb, and udev has a link with its UUID
    monkeypatch.setattr(pool_io, "BLOCK_DEVICES", tmp_path / "class")
    for directory in ("class", "dev", "by-partuuid", "devices/sda/sda3", "devices/sdb/sdb1"):
        (tmp_path / directory).mkdir(parents=True)
    for name in ("sda3", "sdb1"):
        (tmp_path / "devices" / name[:3] / name / "partition").write_text("1\n")
        (tmp_path / "class" / name).symlink_to(tmp_path / "devices" / name[:3] / name)
        (tmp_path / "dev" / name).touch()
    (tmp_path / "by-partuuid" / UUID).symlink_to(tmp_path / "dev" / "sdb1")
    return pools


def read(spec: CollectorSpec) -> dict[str, Sample]:
    collector = spec.create(Options())
    collector.open()
    samples = collector.read()
    collector.close()
    return samples


def values(sample: Sample) -> dict[str, int | None]:
    return dict(zip(NAMES, sample.values, strict=True))


def test_the_buckets_have_their_lower_limit_in_the_name() -> None:
    limits = (0, 32, 65, 131, 262, 524, 1048, 2097, 4194, 8388, 16777, 33554, 67108, 134217, 268435, 536870)
    assert [name for name in NAMES if name.startswith("rd_disk")] == [f"rd_disk_{limit}us" for limit in limits]
    assert len(set(NAMES)) == len(NAMES) == 71


def test_a_pool(pools: list[Pool]) -> None:
    samples = read(POOL_IO)
    assert {key: sample.name for key, sample in samples.items()} == {"2": "boot-pool", "1": "tank"}
    found = values(samples["1"])
    assert [found[name] for name in NAMES[:6]] == [10, 20, 40960, 81920, 1000, 4000]


def test_no_request_of_a_histogram_is_lost(pools: list[Pool]) -> None:
    found = values(read(POOL_IO)["1"])
    for name in HISTOGRAMS:
        buckets = [count for key, count in found.items() if key.startswith(name)]
        assert buckets == [sum(range(15)), *range(15, 29), sum(range(29, 37))]


def test_the_fragmentation_of_a_pool_comes_from_its_data_vdevs(pools: list[Pool]) -> None:
    raidz, mirror = pools[1].storage_vdevs
    raidz.stats = Stats(space=3000, fragmentation=10)
    mirror.stats = Stats(space=1000, fragmentation=51)
    assert values(read(POOL_IO)["1"])["fragmentation"] == 20
    mirror.stats.fragmentation = None
    assert values(read(POOL_IO)["1"])["fragmentation"] is None


def test_a_pool_without_space_has_no_fragmentation(pools: list[Pool]) -> None:
    pools[0].storage_vdevs[0].stats.space = 0
    assert values(read(POOL_IO)["2"])["fragmentation"] is None


def test_the_names_of_vdevs(pools: list[Pool]) -> None:
    assert {key: sample.name for key, sample in read(VDEV_IO).items()} == {
        "21": "boot-pool/data/sda",
        "11": "tank/data/raidz1-0",
        "12": "tank/data/mirror-1",
        "13": "tank/special/mirror-2",
        "14": "tank/dedup/mirror-3",
        "15": "tank/log/sdb",
        "16": "tank/cache/nvme0n1",
    }


def test_a_missing_disk_keeps_the_name_of_zfs(pools: list[Pool], tmp_path: Path) -> None:
    (tmp_path / "by-partuuid" / UUID).unlink()
    assert read(VDEV_IO)["15"].name == f"tank/log/{UUID}"


def test_a_vdev_without_a_partition(pools: list[Pool], tmp_path: Path) -> None:
    (tmp_path / "devices" / "sda" / "sda3" / "partition").unlink()
    assert read(VDEV_IO)["21"].name == "boot-pool/data/sda3"


def test_a_cache_vdev_has_no_fragmentation(pools: list[Pool]) -> None:
    samples = read(VDEV_IO)
    assert values(samples["16"])["fragmentation"] is None
    assert values(samples["15"])["fragmentation"] == 5


def test_a_removed_disk_is_a_reset_and_a_new_one_is_not(pools: list[Pool]) -> None:
    state = CollectorState(VDEV_IO)
    resets = []
    # A third disk is added to a mirror, and then an old one with 700 of the reads is removed
    for ts, reads in ((60, 1000), (120, 1005), (180, 310), (240, 315)):
        pools[1].storage_vdevs[1].stats.ops_read = reads
        resets.append(state.update(ts, float(ts), read(VDEV_IO), lambda key: True)[1])
    assert resets == [[], [], ["12"], []]


def test_a_restart_of_the_daemon_is_not_a_reset(pools: list[Pool]) -> None:
    for spec in (POOL_IO, VDEV_IO):
        samples = read(spec)
        state = CollectorState(spec)
        state.restore({key: sample.values for key, sample in samples.items()})
        assert state.update(60, 60.0, samples, lambda key: True)[1] == []


def test_totals_that_start_again_are_a_reset(pools: list[Pool]) -> None:
    state = CollectorState(POOL_IO)
    state.update(60, 60.0, read(POOL_IO), lambda key: True)
    pools[1].stats = Stats(ops_read=1)
    assert state.update(120, 120.0, read(POOL_IO), lambda key: True)[1] == ["1"]


def test_a_lower_bucket_is_a_reset(pools: list[Pool]) -> None:
    state = CollectorState(POOL_IO)
    state.update(60, 60.0, read(POOL_IO), lambda key: True)
    # The other disks had more requests in this minute than the removed one had before
    pools[1].stats = Stats(ops_read=11)
    pools[1].stats_ex = {**histograms(), "vdev_disk_w_lat_histo": [0] * 37}
    assert state.update(120, 120.0, read(POOL_IO), lambda key: True)[1] == ["1"]


def test_a_kernel_without_histograms(pools: list[Pool]) -> None:
    pools[0].stats_ex = None
    pools[1].stats_ex = {"vdev_tot_r_lat_histo": 7}
    for sample in read(POOL_IO).values():
        assert sample.values[:6] == (10, 20, 40960, 81920, 1000, 4000)
        assert set(sample.values[7:]) == {None}


def test_an_exported_pool_does_not_stop_the_others(pools: list[Pool]) -> None:
    pools[0].exported = True
    assert list(read(POOL_IO)) == ["1"]
    assert "21" not in read(VDEV_IO) and "11" in read(VDEV_IO)
