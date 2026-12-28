from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from truenas_pymetrics.collectors import Options, Sample, pool_usage
from truenas_pymetrics.collectors.pool_usage import POOL_USAGE, PoolUsageCollector
from truenas_pymetrics.state import CollectorState


@dataclass
class Pool:
    """Stands for the pool and for its root dataset. The library has a class for each of them."""

    name: str
    guid: int
    used: int = 0
    available: int = 0
    suspended: bool = False

    def get_properties(self, *, properties: set[object]) -> SimpleNamespace:
        names = {str(getattr(item, "name")).lower() for item in properties}
        return SimpleNamespace(**{name: SimpleNamespace(value=getattr(self, name)) for name in names})


class FakeZFS:
    def __init__(self, pools: list[Pool]) -> None:
        self.pools = pools

    def iter_pools[State](self, *, callback: Callable[[Pool, State], bool], state: State) -> None:
        for pool in self.pools:
            assert callback(pool, state)

    def iter_root_filesystems[State](self, *, callback: Callable[[Pool, State], bool], state: State) -> None:
        for pool in self.pools:
            assert pool.suspended or callback(pool, state)


@pytest.fixture
def pools(monkeypatch: pytest.MonkeyPatch) -> list[Pool]:
    pools = [
        Pool("boot-pool", 2381300984305609167, used=4418371584, available=27828113408),
        Pool("tank", 15577026748845310627, used=3579904, available=9878200320),
    ]
    monkeypatch.setattr(pool_usage, "open_handle", lambda: FakeZFS(pools))
    return pools


def read(collector: PoolUsageCollector) -> dict[str, Sample]:
    collector.open()
    samples = collector.read()
    collector.close()
    return samples


def test_the_key_is_the_guid_of_the_pool(pools: list[Pool]) -> None:
    collector = PoolUsageCollector(Options())
    assert read(collector) == {
        "2381300984305609167": Sample(name="boot-pool", values=(4418371584, 27828113408)),
        "15577026748845310627": Sample(name="tank", values=(3579904, 9878200320)),
    }
    pools[1].name = "renamed"
    assert read(collector)["15577026748845310627"].name == "renamed"


def test_a_suspended_pool_keeps_its_name(pools: list[Pool]) -> None:
    pools[0].suspended = True
    samples = read(PoolUsageCollector(Options()))
    assert samples["2381300984305609167"] == Sample(name="boot-pool", values=(None, None))
    assert samples["15577026748845310627"].values == (3579904, 9878200320)


def test_a_system_without_pools(pools: list[Pool]) -> None:
    pools.clear()
    assert read(PoolUsageCollector(Options())) == {}


def test_a_pool_that_is_imported_again_is_not_a_reset(pools: list[Pool]) -> None:
    state = CollectorState(POOL_USAGE)
    samples = read(PoolUsageCollector(Options()))
    for ts, now in ((300, samples), (600, {}), (900, samples)):
        assert state.update(ts, float(ts), now, lambda key: True) == (now, [])
