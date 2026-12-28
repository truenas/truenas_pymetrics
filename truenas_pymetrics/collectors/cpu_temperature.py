from __future__ import annotations

import os
from pathlib import Path
from statistics import fmean

from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Options, Sample
from truenas_pymetrics.cpu_sensors import Core, find_sensors, read_chips, read_cores, read_text

__all__ = ("CPU_TEMPERATURE", "FIELDS", "CPUTemperatureCollector")

FIELDS = (
    Field(
        name="temperature",
        kind="gauge",
        unit="1/1000 °C",
        description="Temperature of the core of a thread. The entity cpu has the average of all cores.",
    ),
)


class CPUTemperatureCollector:
    def __init__(self, options: Options, sys: Path = Path("/sys")) -> None:
        self.sys = sys
        self.system: tuple[str | None, frozenset[str]] | None = None
        self.cores: tuple[Core, ...] = ()
        self.sensors: dict[Core, Path] = {}

    def open(self) -> None:
        self.system = None

    def close(self) -> None: ...

    def read(self) -> dict[str, Sample]:
        # A driver can load after the daemon starts, and a CPU can go offline
        system = read_text(self.sys / "devices/system/cpu/online"), frozenset(os.listdir(self.sys / "class/hwmon"))
        if system != self.system:
            self.cores = read_cores(self.sys)
            self.sensors = find_sensors(self.cores, read_chips(self.sys))
            self.system = system
        # Virtual machines have no sensors, and rows without values would only use space
        if not self.sensors:
            return {}
        texts = {path: read_text(path) for path in set(self.sensors.values())}
        values = {core: int(text) for core, path in self.sensors.items() if (text := texts[path])}
        average = round(fmean(values.values())) if values else None
        samples = {"cpu": Sample(name="cpu", values=(average,))}
        for core in self.cores:
            for thread in core.threads:
                samples[f"cpu{thread}"] = Sample(name=f"cpu{thread}", values=(values.get(core),))
        return samples


CPU_TEMPERATURE = CollectorSpec(name="cpu_temperature", interval=60, fields=FIELDS, create=CPUTemperatureCollector)
