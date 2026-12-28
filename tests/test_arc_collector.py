from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from truenas_pymetrics.collectors import Options
from truenas_pymetrics.collectors.arc import ARC, ARCCollector

LINES = (Path(__file__).parent / "data" / "arcstats.txt").read_text().splitlines()[2:]
REAL = {name: int(value) for name, _, value in (line.split() for line in LINES)}


def read(monkeypatch: pytest.MonkeyPatch, stats: dict[str, int]) -> dict[str, int | None]:
    monkeypatch.setattr("truenas_pymetrics.collectors.arc.kstat.get_arcstats", lambda: SimpleNamespace(**stats))
    samples = ARCCollector(Options()).read()
    assert [(key, sample.name) for key, sample in samples.items()] == [("arc", "arc")]
    return dict(zip((field.name for field in ARC.fields), samples["arc"].values, strict=True))


def test_the_values_are_the_ones_of_the_kernel(monkeypatch: pytest.MonkeyPatch) -> None:
    values = read(monkeypatch, REAL)
    assert list(values.items()) == list(REAL.items())


def test_another_version_of_zfs(monkeypatch: pytest.MonkeyPatch) -> None:
    stats = {name: value for name, value in REAL.items() if name != "l2_feeds"} | {"new": 1}
    assert read(monkeypatch, stats) == REAL | {"l2_feeds": None}


def test_sizes_and_limits_are_gauges() -> None:
    kinds = {field.name: field.kind for field in ARC.fields}
    # These go down again, although the kernel also counts them with a sum for each CPU
    for name in ("hash_elements", "size", "dbuf_size", "l2_asize", "l2_log_blk_count", "arc_meta_used", "arc_raw_size"):
        assert kinds[name] == "gauge"
    for name in ("hits", "l2_read_bytes", "evict_l2_eligible", "memory_direct_count", "arc_prune"):
        assert kinds[name] == "total"
