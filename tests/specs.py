from __future__ import annotations

from functools import partial

from truenas_pymetrics.collectors.spec import Collector, CollectorSpec, Field, Options, Peak, Sample
from truenas_pymetrics.rates import field_rate


def no_collector(options: Options) -> Collector:
    raise NotImplementedError


READS = Field(name="reads", kind="total", unit="requests", description="Reads")
QUEUE = Field(name="queue", kind="gauge", unit="requests", description="Requests that wait")
WRITES = Field(name="writes", kind="total", unit="requests", description="Writes")
READS_PEAK = Peak(
    name="reads_peak", unit="requests/s", description="Highest rate of reads", rate=partial(field_rate, 0)
)

DISK = CollectorSpec(name="disk", interval=5, fields=(READS, QUEUE), create=no_collector, peaks=(READS_PEAK,))
NEWER_DISK = CollectorSpec(
    name="disk", interval=5, fields=(READS, QUEUE, WRITES), create=no_collector, peaks=(READS_PEAK,)
)
ARC = CollectorSpec(name="arc", interval=60, fields=(READS,), create=no_collector)
TEMPERATURE = CollectorSpec(name="disktemp", interval=300, fields=(QUEUE,), create=no_collector)
COLLECTORS = (DISK, ARC, TEMPERATURE)

# A multiple of 1 hour
T0 = 1_800_000_000


def sample(*values: int | None, name: str = "sda") -> Sample:
    return Sample(name=name, values=values)
