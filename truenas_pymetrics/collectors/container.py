from __future__ import annotations

from collections.abc import Sequence
import os
from pathlib import Path
import re

from truenas_pylibzfs import ZFSException, ZFSProperty, open_handle

from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Options, Sample, Values

__all__ = (
    "CONTAINER",
    "COUNTERS",
    "FIELDS",
    "PRESSURE",
    "READ_SIZE",
    "SCOPE",
    "ContainerCollector",
    "parse_pressure",
    "read_file",
    "root_dataset",
    "select",
)

FIELDS = (
    Field(name="cpu_user_usec", kind="total", unit="µs", description="CPU time in user mode"),
    Field(name="cpu_system_usec", kind="total", unit="µs", description="CPU time in the kernel"),
    Field(
        name="memory_current",
        kind="gauge",
        unit="B",
        description="All memory. For the memory in use, subtract memory_file and add memory_shmem.",
    ),
    Field(name="memory_file", kind="gauge", unit="B", description="Memory for files, which is a cache or a tmpfs"),
    Field(name="memory_shmem", kind="gauge", unit="B", description="Memory for a tmpfs and for shared memory"),
    Field(name="threads", kind="gauge", unit="threads", description="Threads of all processes"),
    Field(name="disk_rd_bytes", kind="total", unit="B", description="Data read from the disks and not from the cache"),
    Field(name="disk_rd_ios", kind="total", unit="requests", description="Reads from the disks"),
    Field(
        name="dataset_rd_bytes", kind="total", unit="B", description="Data read from its dataset, also from the cache"
    ),
    Field(name="dataset_rd_ios", kind="total", unit="requests", description="Reads from its dataset"),
    Field(name="dataset_wr_bytes", kind="total", unit="B", description="Data written to its dataset"),
    Field(name="dataset_wr_ios", kind="total", unit="requests", description="Writes to its dataset"),
    Field(name="cpu_pressure_some", kind="total", unit="µs", description="Time when a thread waited for a CPU"),
    Field(name="cpu_pressure_full", kind="total", unit="µs", description="Time when all threads waited for a CPU"),
    Field(name="memory_pressure_some", kind="total", unit="µs", description="Time when a thread waited for memory"),
    Field(name="memory_pressure_full", kind="total", unit="µs", description="Time when all threads waited for memory"),
    Field(name="io_pressure_some", kind="total", unit="µs", description="Time when a thread waited for a disk"),
    Field(name="io_pressure_full", kind="total", unit="µs", description="Time when all threads waited for a disk"),
    Field(
        name="io_pressure_full_avg60",
        kind="gauge",
        unit="1/100 %",
        description="Share of the last minute when all threads waited for a disk",
    ),
)

READ_SIZE = 65536
# systemd writes each - of a name as \x2d
SCOPE = re.compile(r"machine-lxc\\x2d([0-9]+)\\x2d(.+)\.scope")
PRESSURE = re.compile(rb"avg60=([0-9.]+) .*total=([0-9]+)")
COUNTERS = re.compile(rb"^(nread|reads|nwritten|writes)\s+[0-9]+\s+([0-9]+)$", re.MULTILINE)


def read_file(path: str) -> bytes | None:
    """Return the content of a file of the kernel, or None when it cannot be read. This is much faster than open()."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        data = b""
        while chunk := os.read(fd, READ_SIZE):
            data += chunk
        return data
    except OSError:
        return None
    finally:
        os.close(fd)


def select(data: bytes | None, names: Sequence[bytes]) -> Values:
    """Return some values of a file that has a name and a value in each line."""
    words = (data or b"").split()
    values = dict(zip(words[::2], words[1::2]))
    return tuple(int(values[name]) if name in values else None for name in names)


def parse_pressure(data: bytes | None) -> Values:
    """Return the totals of some and full, and the average of full in hundredths of a percent."""
    lines = PRESSURE.findall(data or b"")
    if len(lines) != 2:
        return None, None, None
    (_, some), (average, full) = lines
    return int(some), int(full), int(average.replace(b".", b""))


class ContainerCollector:
    def __init__(self, options: Options, root: Path = Path("/")) -> None:
        self.machines = str(root / "sys/fs/cgroup/machine.slice")
        self.proc = str(root / "proc")
        # The file with the ZFS counters of each container, by the name of its cgroup
        self.counters: dict[str, str | None] = {}

    def open(self) -> None:
        self.counters = {}

    def close(self) -> None: ...

    def read(self) -> dict[str, Sample]:
        try:
            names = os.listdir(self.machines)
        except FileNotFoundError:
            names = []
        samples = {}
        counters = {}
        for name in names:
            if scope := SCOPE.fullmatch(name):
                counters[name] = self.counters.get(name) or self.find_counters(scope[1])
                values = self.read_container(f"{self.machines}/{name}", counters[name])
                if values is not None:
                    key = scope[2].replace("\\x2d", "-")
                    samples[key] = Sample(name=key, values=values)
        self.counters = counters
        return samples

    def read_container(self, path: str, counters: str | None) -> Values | None:
        cpu = read_file(f"{path}/cpu.stat")
        if cpu is None:
            # The container has just stopped
            return None
        memory = read_file(f"{path}/memory.current")
        threads = read_file(f"{path}/pids.current")
        # The kernel counts the reads of a container but not its writes, because ZFS writes in its own threads
        disks = read_file(f"{path}/io.stat")
        dataset = None if counters is None else read_file(counters)
        zfs = dict(COUNTERS.findall(dataset or b""))
        return (
            *select(cpu, (b"user_usec", b"system_usec")),
            None if memory is None else int(memory),
            *select(read_file(f"{path}/memory.stat"), (b"file", b"shmem")),
            None if threads is None else int(threads),
            None if disks is None else sum(map(int, re.findall(rb" rbytes=([0-9]+)", disks))),
            None if disks is None else sum(map(int, re.findall(rb" rios=([0-9]+)", disks))),
            *(int(zfs[name]) if name in zfs else None for name in (b"nread", b"reads", b"nwritten", b"writes")),
            *parse_pressure(read_file(f"{path}/cpu.pressure"))[:2],
            *parse_pressure(read_file(f"{path}/memory.pressure"))[:2],
            *parse_pressure(read_file(f"{path}/io.pressure")),
        )

    def find_counters(self, leader: str) -> str | None:
        """Return the file with the ZFS counters of the dataset of a container.

        The leader is a process of the host that starts the first process of the container. That one has the root
        directory of the host until the container is ready, and there is no file yet."""
        host = root_dataset(f"{self.proc}/self/mountinfo")
        for pid in (read_file(f"{self.proc}/{leader}/task/{leader}/children") or b"").decode().split():
            dataset = root_dataset(f"{self.proc}/{pid}/mountinfo")
            if dataset is not None and dataset != host:
                try:
                    data = open_handle().open_resource(name=dataset).get_properties(properties={ZFSProperty.OBJSETID})
                except ZFSException:
                    return None
                assert data.objsetid is not None and isinstance(data.objsetid.value, int)
                return f"{self.proc}/spl/kstat/zfs/{dataset.partition('/')[0]}/objset-{data.objsetid.value:#x}"
        return None


def root_dataset(mountinfo: str) -> str | None:
    """Return the dataset that is the root directory of a process."""
    for line in (read_file(mountinfo) or b"").decode().splitlines():
        mount, _, source = line.partition(" - ")
        if mount.split()[4] == "/":
            kind, name = source.split()[:2]
            return name.replace("\\040", " ") if kind == "zfs" else None
    return None


CONTAINER = CollectorSpec(
    name="container",
    interval=5,
    fields=FIELDS,
    create=ContainerCollector,
    # The totals of a cgroup start again with its container, and the ones of the dataset can continue
    reset_fields=("cpu_user_usec", "cpu_system_usec"),
    # The search for the dataset of a new container can wait for ZFS
    runs_in="thread",
)
