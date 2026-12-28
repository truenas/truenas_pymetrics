from __future__ import annotations

from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest
from truenas_pylibzfs import ZFSException

from truenas_pymetrics.collectors import Options, container
from truenas_pymetrics.collectors.container import CONTAINER, FIELDS, ContainerCollector, parse_pressure, root_dataset
from truenas_pymetrics.state import CollectorState

DATASET = "tank/.truenas_containers/containers/test"
UUID = "e560506c-76de-485d-bb46-2b17eec64aea"
HOST_MOUNTS = """\
29 1 0:25 / / ro,relatime - zfs boot-pool/ROOT/28.0.0 ro,xattr,noacl,casesensitive
30 29 0:26 / /mnt rw,noatime - zfs tank rw,xattr,noacl,casesensitive
"""
MOUNTS = """\
788 709 0:87 / / rw,noatime,idmapped - zfs {} rw,xattr,posixacl,casesensitive
789 788 0:90 / /dev rw,nosuid - tmpfs devfs rw,size=64k,mode=755
"""


def saved_files() -> dict[str, str]:
    """The files of a real container, after 12 disks had read for it and after it had written 675 MiB."""
    parts = Path(__file__).parent.joinpath("data/container.txt").read_text().split("@@")[1:]
    return {name: text for name, _, text in (part.partition("\n") for part in parts)}


class System:
    """Simulated files of the kernel for some containers."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.machines = path / "sys/fs/cgroup/machine.slice"
        self.files = saved_files()
        self.kstat = path / "proc/spl/kstat/zfs/tank/objset-0x258"
        self.write("proc/self/mountinfo", HOST_MOUNTS)
        self.write("proc/spl/kstat/zfs/tank/objset-0x258", self.files.pop("kstat"))
        self.lookups: list[str] = []
        self.error: Exception | None = None

    def write(self, name: str, text: str) -> None:
        file = self.path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)

    def start(self, leader: int = 40352, uuid: str = UUID, mounts: str = MOUNTS.format(DATASET)) -> Path:
        name = f"machine-lxc-{leader}-{uuid}".replace("-", "\\x2d").replace("machine\\x2d", "machine-")
        for file, text in self.files.items():
            self.write(f"sys/fs/cgroup/machine.slice/{name}.scope/{file}", text)
        self.write(f"proc/{leader}/task/{leader}/children", f"{leader + 4} ")
        self.write(f"proc/{leader + 4}/mountinfo", mounts)
        return self.machines / f"{name}.scope"

    def open_resource(self, *, name: str) -> SimpleNamespace:
        self.lookups.append(name)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            get_properties=lambda *, properties: SimpleNamespace(objsetid=SimpleNamespace(value=0x258))
        )


@pytest.fixture
def system(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> System:
    system = System(tmp_path)
    monkeypatch.setattr(container, "open_handle", lambda: system)
    return system


@pytest.fixture
def collector(system: System) -> ContainerCollector:
    collector = ContainerCollector(Options(), system.path)
    collector.open()
    return collector


def read(collector: ContainerCollector, key: str = UUID) -> dict[str, int | None]:
    return dict(zip((field.name for field in FIELDS), collector.read()[key].values, strict=True))


def test_the_values_are_the_ones_of_the_kernel(system: System, collector: ContainerCollector) -> None:
    system.start()
    assert read(collector) == {
        "cpu_user_usec": 3797218,
        "cpu_system_usec": 6248840,
        "memory_current": 39301120,
        "memory_file": 23257088,
        "memory_shmem": 81920,
        "threads": 12,
        "disk_rd_bytes": 4090761216,
        "disk_rd_ios": 62421,
        "dataset_rd_bytes": 3671149503,
        "dataset_rd_ios": 59769,
        "dataset_wr_bytes": 707812519,
        "dataset_wr_ios": 19763,
        "cpu_pressure_some": 5382,
        "cpu_pressure_full": 5373,
        "memory_pressure_some": 0,
        "memory_pressure_full": 0,
        "io_pressure_some": 164759,
        "io_pressure_full": 159361,
        "io_pressure_full_avg60": 0,
    }


def test_the_dataset_is_searched_one_time(system: System, collector: ContainerCollector) -> None:
    system.start()
    for _ in range(3):
        read(collector)
    assert system.lookups == [DATASET]


def test_other_machines_are_left_out(system: System, collector: ContainerCollector) -> None:
    scope = system.start()
    shutil.copytree(scope, system.machines / r"machine-qemu\x2d1\x2d1_vm.scope")
    (system.machines / "cgroup.procs").write_text("")
    assert list(collector.read()) == [UUID]


def test_a_system_without_containers(collector: ContainerCollector) -> None:
    assert collector.read() == {}


def test_a_container_that_starts_has_the_root_directory_of_the_host(
    system: System, collector: ContainerCollector
) -> None:
    system.start(mounts=HOST_MOUNTS)
    values = read(collector)
    assert (values["threads"], values["dataset_rd_bytes"], values["dataset_wr_bytes"]) == (12, None, None)
    assert system.lookups == []
    system.start()
    assert read(collector)["dataset_wr_bytes"] == 707812519


def test_a_dataset_that_zfs_does_not_find(system: System, collector: ContainerCollector) -> None:
    system.start()
    system.error = ZFSException("dataset does not exist")
    assert read(collector)["dataset_rd_ios"] is None
    system.error = None
    assert read(collector)["dataset_rd_ios"] == 59769


def test_a_container_that_stops_during_the_read(system: System, collector: ContainerCollector) -> None:
    (system.start() / "cpu.stat").unlink()
    system.start(leader=50000, uuid="8f49028a-4fdf-47a3-9e43-86904eaf2b45")
    assert list(collector.read()) == ["8f49028a-4fdf-47a3-9e43-86904eaf2b45"]


def test_files_that_the_kernel_does_not_have(system: System, collector: ContainerCollector) -> None:
    scope = system.start()
    for file in scope.iterdir():
        if file.name != "cpu.stat":
            file.unlink()
    system.kstat.unlink()
    values = read(collector)
    assert {name for name, value in values.items() if value is not None} == {"cpu_user_usec", "cpu_system_usec"}


def test_a_container_that_has_not_read_from_a_disk(system: System, collector: ContainerCollector) -> None:
    (system.start() / "io.stat").write_text("")
    values = read(collector)
    assert (values["disk_rd_bytes"], values["disk_rd_ios"]) == (0, 0)


def test_a_container_that_starts_again(system: System, collector: ContainerCollector) -> None:
    state = CollectorState(CONTAINER)

    def resets(ts: int) -> list[str]:
        return state.update(ts, float(ts), collector.read(), lambda key: True)[1]

    old = system.start()
    assert resets(5) == resets(10) == []
    # This is faster than a tick, so the container is there in each read
    shutil.rmtree(old)
    new = system.start(leader=50000)
    (new / "cpu.stat").write_text("usage_usec 30\nuser_usec 10\nsystem_usec 20\n")
    assert resets(15) == [UUID]
    assert system.lookups == [DATASET, DATASET]
    shutil.rmtree(new)
    assert resets(20) == []
    system.start(leader=60000)
    assert resets(25) == [UUID]


def test_the_average_pressure_is_in_hundredths_of_a_percent() -> None:
    text = b"some avg10=0.00 avg60=1.50 avg300=0.00 total=7\nfull avg10=9.00 avg60=12.34 avg300=5.00 total=6\n"
    assert parse_pressure(text) == (7, 6, 1234)
    assert parse_pressure(b"") == parse_pressure(None) == (None, None, None)


def test_the_root_dataset(tmp_path: Path) -> None:
    file = tmp_path / "mountinfo"
    file.write_text(MOUNTS.format(r"my\040pool/test"))
    assert root_dataset(str(file)) == "my pool/test"
    file.write_text("1 1 0:1 / / rw - overlay overlay rw\n")
    assert root_dataset(str(file)) is None
    assert root_dataset(str(tmp_path / "missing")) is None
