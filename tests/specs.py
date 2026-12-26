from __future__ import annotations

from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Peak, Sample

READS = Field(name="reads", kind="total", unit="requests", description="Reads")
QUEUE = Field(name="queue", kind="gauge", unit="requests", description="Requests that wait")
WRITES = Field(name="writes", kind="total", unit="requests", description="Writes")
READS_PEAK = Peak(name="reads_peak", unit="requests/s", description="Highest rate of reads")

DISK = CollectorSpec(name="disk", interval=5, fields=(READS, QUEUE), peaks=(READS_PEAK,))
NEWER_DISK = CollectorSpec(name="disk", interval=5, fields=(READS, QUEUE, WRITES), peaks=(READS_PEAK,))
ARC = CollectorSpec(name="arc", interval=60, fields=(READS,))
TEMPERATURE = CollectorSpec(name="disktemp", interval=300, fields=(QUEUE,))
COLLECTORS = (DISK, ARC, TEMPERATURE)

# A multiple of 1 hour
T0 = 1_800_000_000


def sample(*values: int | None, name: str = "sda") -> Sample:
    return Sample(name=name, values=values)
