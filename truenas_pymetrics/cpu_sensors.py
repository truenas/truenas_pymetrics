from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
import re

__all__ = ("DRIVERS", "Chip", "Core", "find_sensors", "parse_cpus", "read_chips", "read_cores", "read_text", "split")

DRIVERS = ("coretemp", "k10temp", "k8temp", "via_cputemp", "cpu_thermal")


@dataclass(frozen=True, slots=True, kw_only=True)
class Core:
    """A physical core. The number is unique only in its package, and cache names the CPUs with the same L3 cache."""

    package: int
    number: int
    cache: str
    threads: tuple[int, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Chip:
    """A temperature chip of a CPU, with the file of each sensor by its label."""

    driver: str
    device: str
    sensors: dict[str, Path]


def read_text(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def parse_cpus(text: str) -> tuple[int, ...]:
    """Return the numbers in a list of the kernel such as 0-3,8."""
    numbers: list[int] = []
    for part in text.split(","):
        first, _, last = part.partition("-")
        numbers += range(int(first), int(last or first) + 1)
    return tuple(numbers)


def split[T](items: Sequence[T], count: int) -> list[Sequence[T]]:
    """Return the items in equal parts, or no parts when that is not possible."""
    size, rest = divmod(len(items), count) if count else (0, 0)
    return [items[start : start + size] for start in range(0, len(items), size)] if size and not rest else []


def read_cores(sys: Path) -> tuple[Core, ...]:
    """Return the cores that are online, in the order of their packages and numbers."""
    cores = {}
    for cpu in sys.glob("devices/system/cpu/cpu[0-9]*"):
        threads = read_text(cpu / "topology/core_cpus_list")
        if threads and threads not in cores:
            cores[threads] = Core(
                package=int(read_text(cpu / "topology/physical_package_id") or 0),
                number=int(read_text(cpu / "topology/core_id") or 0),
                cache=read_text(cpu / "cache/index3/shared_cpu_list") or "",
                threads=parse_cpus(threads),
            )
    return tuple(sorted(cores.values(), key=lambda core: (core.package, core.number, core.threads)))


def read_chips(sys: Path) -> tuple[Chip, ...]:
    """Return the temperature chips of the CPUs, in the order of their device names."""
    chips = []
    for path in sys.glob("class/hwmon/hwmon*"):
        driver = read_text(path / "name")
        if driver in DRIVERS:
            names = [file.name.removesuffix("_input") for file in path.glob("temp*_input")]
            sensors = {read_text(path / f"{name}_label") or name: path / f"{name}_input" for name in names}
            chips.append(Chip(driver=driver, device=(path / "device").resolve().name, sensors=sensors))
    return tuple(sorted(chips, key=lambda chip: chip.device))


def find_sensors(cores: Sequence[Core], chips: Sequence[Chip]) -> dict[Core, Path]:
    """Return the file with the temperature of each core that has a sensor.

    An Intel chip has a sensor for each core, and its labels have the package and the number of the core. The labels of
    an AMD chip name only the CCD, which is a die with some of the cores, and the kernel does not say which cores these
    are. The NUMA node does not even give the package, because it is the same for the chips of all packages. But the
    order of the PCI addresses is the order of the packages, and the order of the labels is the order of the core
    numbers. The numbers in the labels can have gaps. A Zen 2 CCD has two L3 caches, and later ones have one."""
    sensors: dict[Core, Path] = {}
    numbers = {(core.package, core.number): core for core in cores}
    for chip in chips:
        if chip.driver == "coretemp":
            # Old CPUs do not have the label of the package
            label = next((label for label in chip.sensors if label.startswith("Package id ")), chip.device)
            package = int(re.findall(r"\d+", label)[-1])
            for label, path in chip.sensors.items():
                if label.startswith("Core ") and (core := numbers.get((package, int(label[5:])))):
                    sensors[core] = path

    others = [chip for chip in chips if chip.driver != "coretemp"]
    packages = sorted({core.package for core in cores})
    for package, own_chips in zip(packages, split(others, len(packages))):
        groups: dict[str, list[Core]] = {}
        for core in cores:
            if core.package == package:
                groups.setdefault(core.cache, []).append(core)
        # The first EPYC and Threadripper have one chip for each die
        for chip, caches in zip(own_chips, split(list(groups.values()), len(own_chips))):
            add_chip(sensors, chip, caches)
    return sensors


def add_chip(sensors: dict[Core, Path], chip: Chip, caches: Sequence[Sequence[Core]]) -> None:
    # Tctl is for the control of the fans. On some CPUs it is up to 27 degrees too high, and only these have Tdie.
    whole = chip.sensors.get("Tdie") or chip.sensors.get("Tctl") or chip.sensors.get("temp1")
    if whole is not None:
        sensors.update({core: whole for cache in caches for core in cache})
    if "Tdie" not in chip.sensors:
        dies = sorted((int(label[4:]), path) for label, path in chip.sensors.items() if label.startswith("Tccd"))
        for (_, path), part in zip(dies, split(caches, len(dies))):
            sensors.update({core: path for cache in part for core in cache})
