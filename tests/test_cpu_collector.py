from __future__ import annotations

from pathlib import Path

from truenas_pymetrics.collectors import Options
from truenas_pymetrics.collectors.cpu import FIELDS, CPUCollector
from truenas_pymetrics.rates import busy_share, field_rate, rate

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


def test_the_busy_share() -> None:
    zero = (0,) * 10
    assert busy_share(zero, (100, 0, 50, 800, 50, 0, 0, 0, 0, 0)) == 150
    # user has the time of virtual machines already
    assert busy_share(zero, (100, 0, 50, 800, 50, 0, 0, 0, 100, 0)) == 150
    # iowait went down by 20, and idle went up by the same amount
    assert busy_share((0, 0, 0, 0, 100, 0, 0, 0), (50, 0, 0, 70, 80, 0, 0, 0)) == 500
    assert busy_share(zero, zero) is None
    assert busy_share(zero, (1, 0, 0, None, 0, 0, 0, 0, 0, 0)) is None
    assert busy_share((10, 0, 0, 0, 0, 0, 0, 0), (5, 0, 0, 100, 0, 0, 0, 0)) == 0


def test_the_rate_rule() -> None:
    assert rate(100, 350, 10, 15) == 50
    assert rate(None, 350, 10, 15) is None
    assert rate(100, None, 10, 15) is None
    assert rate(350, 100, 10, 15) is None
    assert rate(100, 350, 10, 10) is None
    assert rate(100, 350, 10, 15, [10, 16]) == 50
    assert rate(100, 350, 10, 15, [15]) is None
    assert field_rate(1, 512)((0, 10), (0, 20), 5.12) == 1000
    assert field_rate(1)((0, None), (0, 20), 5) is None
