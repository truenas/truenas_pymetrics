from __future__ import annotations

from pathlib import Path

from truenas_pymetrics.collectors import Options
from truenas_pymetrics.collectors.memory import MEMINFO, MEMORY, MemoryCollector

REAL = """\
MemTotal:       263902696 kB
MemFree:        254128692 kB
MemAvailable:   253288532 kB
Buffers:            4244 kB
Cached:           154264 kB
SwapCached:            0 kB
Active:           805052 kB
Inactive:           9488 kB
Active(anon):     663752 kB
Inactive(anon):        0 kB
Active(file):     141300 kB
Inactive(file):     9488 kB
Unevictable:        3084 kB
Mlocked:               0 kB
SwapTotal:             0 kB
SwapFree:              0 kB
Zswap:                 0 kB
Zswapped:              0 kB
Dirty:               112 kB
Writeback:             0 kB
AnonPages:        658024 kB
Mapped:            57792 kB
Shmem:              7796 kB
KReclaimable:     443848 kB
Slab:            1291548 kB
SReclaimable:     443848 kB
SUnreclaim:       847700 kB
KernelStack:       32752 kB
PageTables:         9440 kB
SecPageTables:      2840 kB
NFS_Unstable:          0 kB
Bounce:                0 kB
WritebackTmp:          0 kB
CommitLimit:    131951348 kB
Committed_AS:    1523020 kB
VmallocTotal:   34359738367 kB
VmallocUsed:     1563264 kB
VmallocChunk:          0 kB
Percpu:            87040 kB
HardwareCorrupted:     0 kB
AnonHugePages:    452608 kB
ShmemHugePages:        0 kB
ShmemPmdMapped:        0 kB
FileHugePages:         0 kB
FilePmdMapped:         0 kB
Unaccepted:            0 kB
Balloon:               0 kB
HugePages_Total:       0
HugePages_Free:        0
HugePages_Rsvd:        0
HugePages_Surp:        0
Hugepagesize:       2048 kB
Hugetlb:               0 kB
DirectMap4k:      271604 kB
DirectMap2M:    11073536 kB
DirectMap1G:    257949696 kB
"""


def read(path: Path, text: str) -> dict[str, int | None]:
    path.write_text(text)
    collector = MemoryCollector(Options(), path)
    collector.open()
    samples = collector.read()
    collector.close()
    assert [(key, sample.name) for key, sample in samples.items()] == [("memory", "memory")]
    return dict(zip((field.name for field in MEMORY.fields), samples["memory"].values, strict=True))


def test_sizes_are_in_bytes_and_huge_pages_are_counts(tmp_path: Path) -> None:
    values = read(tmp_path / "meminfo", REAL)
    numbers = [int(line.split()[1]) * (1024 if line.endswith("kB") else 1) for line in REAL.splitlines()]
    assert list(values.values()) == numbers
    assert values["mem_total"] == 263902696 * 1024
    assert values["active_anon"] == 663752 * 1024
    assert values["direct_map_1g"] == 257949696 * 1024


def test_the_names_are_the_ones_of_the_kernel() -> None:
    for name, field in MEMINFO.items():
        assert field.name.replace("_", "") == "".join(letter for letter in name if letter.isalnum()).lower()


def test_another_kernel(tmp_path: Path) -> None:
    before = read(tmp_path / "meminfo", REAL)
    values = read(
        tmp_path / "meminfo",
        "NewFirst: 1 kB\nNoValue:\n" + REAL.replace("Bounce:                0 kB\n", "") + "NewLast(x): 2 kB\n",
    )
    assert values == before | {"bounce": None}
