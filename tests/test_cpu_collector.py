from __future__ import annotations

from pathlib import Path

from truenas_pymetrics.collectors import Options
from truenas_pymetrics.collectors.cpu import FIELDS, CPUCollector

REAL = """\
cpu  10505 0 11151 982750 6306 0 1674 16 0 0
cpu0 2191 0 3058 245851 1793 0 280 5 0 0
cpu1 1513 0 2471 246976 1124 0 1214 3 0 0
intr 2203462 8 9 0 0
cpufake 1
"""


def test_the_values_are_the_ones_of_the_kernel(tmp_path: Path) -> None:
    path = tmp_path / "stat"
    path.write_text(REAL)
    collector = CPUCollector(Options(), path)
    collector.open()
    for _ in range(2):
        samples = collector.read()
        assert list(samples) == ["cpu", "cpu0", "cpu1"]
        assert samples["cpu"].values == (10505, 0, 11151, 982750, 6306, 0, 1674, 16, 0, 0)
    collector.close()
    assert len(FIELDS) == 10


def test_a_cpu_that_goes_offline_has_no_row(tmp_path: Path) -> None:
    path = tmp_path / "stat"
    path.write_text(REAL.replace("cpu1 1513 0 2471 246976 1124 0 1214 3 0 0\n", ""))
    collector = CPUCollector(Options(), path)
    collector.open()
    assert list(collector.read()) == ["cpu", "cpu0"]
    collector.close()
