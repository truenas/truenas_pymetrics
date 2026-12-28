from __future__ import annotations

from pathlib import Path

import pytest

from truenas_pymetrics.collectors import Options, Sample
from truenas_pymetrics.collectors.system import SYSTEM, SystemCollector
from truenas_pymetrics.state import CollectorState

STAT = """\
cpu  10505 0 11151 982750 6306 0 1674 16 0 0
cpu0 2191 0 3058 245851 1793 0 280 5 0 0
intr 9400242 41 0 0 0 1 1
ctxt 10151826
btime 1798464563
processes 23060
procs_running 1
procs_blocked 2
softirq 6401845 19 1169433 228 463977 3617 0 304 2965557 0 1798710
"""


@pytest.fixture
def proc(tmp_path: Path) -> Path:
    (tmp_path / "loadavg").write_text("12.05 0.30 0.00 3/1927 22930\n")
    (tmp_path / "uptime").write_text("6885.91 873934.97\n")
    (tmp_path / "stat").write_text(STAT)
    return tmp_path


def read(proc: Path) -> dict[str, Sample]:
    collector = SystemCollector(Options(), proc)
    collector.open()
    samples = collector.read()
    collector.close()
    return samples


def test_the_values_are_the_ones_of_the_kernel(proc: Path) -> None:
    samples = read(proc)
    assert [(key, sample.name) for key, sample in samples.items()] == [("system", "system")]
    assert dict(zip((field.name for field in SYSTEM.fields), samples["system"].values, strict=True)) == {
        "load1": 1205,
        "load5": 30,
        "load15": 0,
        "threads_running": 3,
        "threads": 1927,
        "uptime": 6885,
        "intr": 9400242,
        "ctxt": 10151826,
        "processes": 23060,
        "procs_blocked": 2,
    }


def test_a_kernel_without_a_line(proc: Path) -> None:
    (proc / "stat").write_text(STAT.replace("processes 23060\n", "new\n"))
    assert read(proc)["system"].values[-4:] == (9400242, 10151826, None, 2)


def test_the_interrupts_of_one_cpu_start_again_at_zero(proc: Path) -> None:
    state = CollectorState(SYSTEM)
    intr = SYSTEM.index("intr")
    stored = []
    for number, total in enumerate((3 * 2**32 + 100, 2 * 2**32 + 600, 2 * 2**32 + 700)):
        (proc / "stat").write_text(STAT.replace("9400242", str(total)))
        rows, resets = state.update(number * 60, number * 60.0, read(proc), lambda key: True)
        assert resets == []
        stored.append(rows["system"].values[intr])
    assert stored == [3 * 2**32 + 100, 3 * 2**32 + 600, 3 * 2**32 + 700]
