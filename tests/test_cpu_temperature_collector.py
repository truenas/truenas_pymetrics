from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from truenas_pymetrics.collectors import Options
from truenas_pymetrics.collectors.cpu_temperature import CPUTemperatureCollector
from truenas_pymetrics.cpu_sensors import parse_cpus, split

type CoreData = tuple[int, int, str, str]
type ChipData = tuple[str, str, Mapping[str, int]]


def make_sys(path: Path, cores: Sequence[CoreData], chips: Sequence[ChipData]) -> Path:
    """Write the files of cores (package, core_id, threads, CPUs with the same L3 cache) and of temperature chips."""
    online = []
    for package, number, threads, cache in cores:
        for thread in parse_cpus(threads):
            online.append(thread)
            cpu = path / f"devices/system/cpu/cpu{thread}"
            (cpu / "topology").mkdir(parents=True)
            (cpu / "topology/physical_package_id").write_text(f"{package}\n")
            (cpu / "topology/core_id").write_text(f"{number}\n")
            (cpu / "topology/core_cpus_list").write_text(f"{threads}\n")
            if cache:
                (cpu / "cache/index3").mkdir(parents=True)
                (cpu / "cache/index3/shared_cpu_list").write_text(f"{cache}\n")
    (path / "devices/system/cpu/cpufreq").mkdir()
    (path / "devices/system/cpu/online").write_text(",".join(map(str, sorted(online))))
    (path / "class/hwmon").mkdir(parents=True)
    for number, (device, driver, sensors) in enumerate(chips):
        add_chip(path, number, device, driver, sensors)
    return path


def add_chip(path: Path, number: int, device: str, driver: str, sensors: Mapping[str, int]) -> None:
    hwmon = path / f"class/hwmon/hwmon{number}"
    hwmon.mkdir()
    (path / "devices" / device).mkdir(exist_ok=True)
    (hwmon / "device").symlink_to(path / "devices" / device)
    (hwmon / "name").write_text(f"{driver}\n")
    for index, (label, value) in enumerate(sensors.items(), 1):
        (hwmon / f"temp{index}_input").write_text(f"{value}\n")
        if label != f"temp{index}":
            (hwmon / f"temp{index}_label").write_text(f"{label}\n")


def read(path: Path) -> dict[str, int | None]:
    collector = CPUTemperatureCollector(Options(), path)
    collector.open()
    samples = collector.read()
    collector.close()
    assert all(sample.name == key for key, sample in samples.items())
    return {key: sample.values[0] for key, sample in samples.items()}


def epyc_7513_cores() -> list[CoreData]:
    """Two packages with 32 cores each. Every 8 cores have their own L3 cache."""
    return [
        (
            cpu // 32,
            cpu % 32,
            f"{cpu},{cpu + 64}",
            f"{cpu // 8 * 8}-{cpu // 8 * 8 + 7},{cpu // 8 * 8 + 64}-{cpu // 8 * 8 + 71}",
        )
        for cpu in range(64)
    ]


def test_two_epyc_packages(tmp_path: Path) -> None:
    """The labels are the ones of a real system, where a load on one group of cores has shown which label it has."""
    first = {"Tctl": 40000, "Tccd1": 36250, "Tccd3": 38750, "Tccd5": 36750, "Tccd7": 40000}
    second = {"Tctl": 35875, "Tccd1": 32250, "Tccd3": 32500, "Tccd5": 32000, "Tccd7": 33750}
    chips = [("0000:00:19.3", "k10temp", second), ("0000:00:18.3", "k10temp", first)]
    values = read(make_sys(tmp_path, epyc_7513_cores(), chips))
    assert len(values) == 129
    for cpu, value in (
        (0, 36250),
        (7, 36250),
        (8, 38750),
        (16, 36750),
        (31, 40000),
        (32, 32250),
        (47, 32500),
        (63, 33750),
    ):
        assert values[f"cpu{cpu}"] == values[f"cpu{cpu + 64}"] == value
    assert values["cpu"] == round((36250 + 38750 + 36750 + 40000 + 32250 + 32500 + 32000 + 33750) / 8)


def test_an_epyc_whose_core_numbers_have_another_order_than_the_threads(tmp_path: Path) -> None:
    caches = ["0-3", "24-27", "8-11", "16-19", "4-7", "28-31", "12-15", "20-23"]
    cores = [
        (0, 8 * n + i, str(cpu), cache) for n, cache in enumerate(caches) for i, cpu in enumerate(parse_cpus(cache))
    ]
    sensors = {"Tctl": 45500} | {f"Tccd{n + 1}": 30000 + n for n in range(8)}
    values = read(make_sys(tmp_path, cores, [("0000:00:18.3", "k10temp", sensors)]))
    assert [values[f"cpu{cpu}"] for cpu in (0, 24, 8, 16, 4, 28, 12, 20)] == [30000 + n for n in range(8)]


def test_an_epyc_without_labels_for_the_dies(tmp_path: Path) -> None:
    values = read(make_sys(tmp_path, epyc_7513_cores()[:32], [("0000:00:18.3", "k10temp", {"Tctl": 44500})]))
    assert len(values) == 65
    assert set(values.values()) == {44500}


def test_labels_that_do_not_fit_the_cores(tmp_path: Path) -> None:
    sensors = {"Tctl": 50000, "Tccd1": 1, "Tccd2": 2, "Tccd3": 3}
    values = read(make_sys(tmp_path, epyc_7513_cores()[:32], [("0000:00:18.3", "k10temp", sensors)]))
    assert set(values.values()) == {50000}


def test_a_zen_2_die_with_two_caches(tmp_path: Path) -> None:
    cores = [(0, cpu + cpu // 3, f"{cpu},{cpu + 12}", str(cpu // 3)) for cpu in range(12)]
    sensors = {"Tctl": 60000, "Tccd1": 41000, "Tccd2": 42000}
    values = read(make_sys(tmp_path, cores, [("0000:00:18.3", "k10temp", sensors)]))
    assert [values[f"cpu{cpu}"] for cpu in (0, 5, 17, 6, 11, 23)] == [41000, 41000, 41000, 42000, 42000, 42000]


def test_a_threadripper_with_a_chip_for_each_die(tmp_path: Path) -> None:
    cores = [(0, cpu, f"{cpu},{cpu + 16}", str(cpu // 4)) for cpu in range(16)]
    chips = [
        ("0000:00:18.3", "k10temp", {"Tctl": 67000, "Tdie": 40000, "Tccd1": 65500}),
        ("0000:00:19.3", "k10temp", {"Tctl": 68000, "Tdie": 41000, "Tccd1": 65500}),
    ]
    values = read(make_sys(tmp_path, cores, chips))
    assert [values[f"cpu{cpu}"] for cpu in (0, 7, 23, 8, 15, 31)] == [40000, 40000, 40000, 41000, 41000, 41000]


def test_two_xeon_packages(tmp_path: Path) -> None:
    cores = [(cpu // 16, cpu % 16, f"{cpu},{cpu + 32}", str(cpu // 16)) for cpu in range(32)]
    # The device names have the opposite order here, because the label decides
    chips = [
        ("coretemp.1", "coretemp", {f"Core {n}": 29000 + n for n in range(16)} | {"Package id 0": 41000}),
        ("coretemp.0", "coretemp", {"Package id 1": 42000} | {f"Core {n}": 36000 + n for n in range(16)}),
    ]
    values = read(make_sys(tmp_path, cores, chips))
    assert [values[f"cpu{cpu}"] for cpu in (0, 15, 32, 16, 31, 63)] == [29000, 29015, 29000, 36000, 36015, 36015]


def test_an_atom_with_gaps_in_the_core_numbers(tmp_path: Path) -> None:
    sensors = {"Package id 0": 37000} | {f"Core {n * 2}": 32000 + n for n in range(8)}
    chips = [("coretemp.0", "coretemp", sensors), ("0-0018", "jc42", {"temp1": 25000})]
    values = read(make_sys(tmp_path, [(0, n * 2, str(n), "") for n in range(8)], chips))
    assert values == {"cpu": round(32003.5)} | {f"cpu{n}": 32000 + n for n in range(8)}


def test_a_chip_without_labels(tmp_path: Path) -> None:
    cores = [(0, n, str(n), "") for n in range(2)]
    assert read(make_sys(tmp_path, cores, [("0000:00:18.3", "k8temp", {"temp1": 39000})])) == {
        "cpu": 39000,
        "cpu0": 39000,
        "cpu1": 39000,
    }


def test_a_single_package_whose_number_is_not_0(tmp_path: Path) -> None:
    cores = [(1, n, str(n), "") for n in range(4)]
    values = read(make_sys(tmp_path, cores, [("0000:00:18.3", "k10temp", {"temp1": 41500})]))
    assert values == dict.fromkeys(("cpu", "cpu0", "cpu1", "cpu2", "cpu3"), 41500)


def test_a_sensor_without_a_value(tmp_path: Path) -> None:
    cores = [(0, n, str(n), "") for n in range(3)]
    path = make_sys(tmp_path, cores, [("coretemp.0", "coretemp", {"Core 0": 30000, "Core 1": 40000})])
    collector = CPUTemperatureCollector(Options(), path)
    collector.open()
    assert {key: sample.values[0] for key, sample in collector.read().items()} == {
        "cpu": 35000,
        "cpu0": 30000,
        "cpu1": 40000,
        "cpu2": None,
    }
    (path / "class/hwmon/hwmon0/temp1_input").unlink()
    assert collector.read()["cpu0"].values == (None,)
    assert collector.read()["cpu"].values == (40000,)
    (path / "class/hwmon/hwmon0/temp2_input").unlink()
    assert {sample.values for sample in collector.read().values()} == {(None,)}


def test_a_driver_that_loads_late_and_a_cpu_that_goes_offline(tmp_path: Path) -> None:
    path = make_sys(tmp_path, [(0, n, str(n), "") for n in range(2)], [])
    collector = CPUTemperatureCollector(Options(), path)
    collector.open()
    assert collector.read() == {}
    add_chip(path, 0, "coretemp.0", "coretemp", {"Core 0": 30000, "Core 1": 40000})
    assert collector.read().keys() == {"cpu", "cpu0", "cpu1"}
    (path / "devices/system/cpu/cpu1/topology/core_cpus_list").unlink()
    (path / "devices/system/cpu/online").write_text("0\n")
    assert collector.read().keys() == {"cpu", "cpu0"}


@pytest.mark.parametrize(
    ("text", "numbers"), [("0", (0,)), ("0,64", (0, 64)), ("0-2,8-9", (0, 1, 2, 8, 9)), ("10-11", (10, 11))]
)
def test_lists_of_cpus(text: str, numbers: tuple[int, ...]) -> None:
    assert parse_cpus(text) == numbers


def test_equal_parts() -> None:
    assert split([1, 2, 3, 4], 2) == [[1, 2], [3, 4]]
    assert split([1, 2, 3], 2) == split([1], 2) == split([1], 0) == split([], 1) == []
