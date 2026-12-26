from __future__ import annotations

from io import BufferedReader
from pathlib import Path

from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Options, Peak, Sample
from truenas_pymetrics.rates import busy_share

__all__ = ("CPU", "FIELDS", "CPUCollector")

FIELDS = (
    Field(
        name="user", kind="total", unit="1/100 s", description="Time in user mode, with the time of virtual machines"
    ),
    Field(name="nice", kind="total", unit="1/100 s", description="Time in user mode with a low priority"),
    Field(name="system", kind="total", unit="1/100 s", description="Time in the kernel"),
    Field(name="idle", kind="total", unit="1/100 s", description="Time without work"),
    Field(
        name="iowait", kind="total", unit="1/100 s", description="Idle time while a disk request waits. It can go down."
    ),
    Field(name="irq", kind="total", unit="1/100 s", description="Time for hardware interrupts"),
    Field(name="softirq", kind="total", unit="1/100 s", description="Time for software interrupts"),
    Field(name="steal", kind="total", unit="1/100 s", description="Time that the hypervisor gave to other systems"),
    Field(name="guest", kind="total", unit="1/100 s", description="Time of virtual machines, which user has too"),
    Field(name="guest_nice", kind="total", unit="1/100 s", description="Time of virtual machines, which nice has too"),
)


class CPUCollector:
    def __init__(self, options: Options, path: Path = Path("/proc/stat")) -> None:
        self.path = path
        self.file: BufferedReader | None = None

    def open(self) -> None:
        self.file = self.path.open("rb")

    def close(self) -> None:
        if self.file is not None:
            self.file.close()
            self.file = None

    def read(self) -> dict[str, Sample]:
        assert self.file is not None
        self.file.seek(0)
        samples = {}
        for line in self.file:
            # The cpu lines are the first ones, and the interrupt line after them is very long
            if not line.startswith(b"cpu"):
                break
            name, *numbers = line.decode().split()
            values = [int(number) for number in numbers[: len(FIELDS)]]
            samples[name] = Sample(name=name, values=(*values, *[None] * (len(FIELDS) - len(values))))
        return samples


CPU = CollectorSpec(
    name="cpu",
    interval=5,
    fields=FIELDS,
    create=CPUCollector,
    # There are no reset fields. The totals start again only at a boot, and iowait can go down.
    peaks=(Peak(name="busy_peak", unit="1/1000", description="Highest busy share", rate=busy_share),),
)
