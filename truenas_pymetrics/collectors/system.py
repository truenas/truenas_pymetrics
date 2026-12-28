from __future__ import annotations

from pathlib import Path

from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Options, Sample

__all__ = ("FIELDS", "STAT_FIELDS", "SYSTEM", "SystemCollector")

# These have the names of their lines in /proc/stat
STAT_FIELDS = (
    # The kernel adds this up from counts for each CPU, and some of these have only 32 bits
    Field(name="intr", kind="total", unit="interrupts", description="Interrupts", bits32=True),
    Field(name="ctxt", kind="total", unit="switches", description="Changes from one thread to another"),
    Field(name="processes", kind="total", unit="threads", description="Processes and threads that were started"),
    Field(name="procs_blocked", kind="gauge", unit="threads", description="Threads that wait for I/O"),
)
FIELDS = (
    Field(name="load1", kind="gauge", unit="1/100", description="Load average of 1 minute"),
    Field(name="load5", kind="gauge", unit="1/100", description="Load average of 5 minutes"),
    Field(name="load15", kind="gauge", unit="1/100", description="Load average of 15 minutes"),
    Field(name="threads_running", kind="gauge", unit="threads", description="Threads that run or wait for a CPU"),
    Field(name="threads", kind="gauge", unit="threads", description="All threads"),
    Field(name="uptime", kind="gauge", unit="s", description="Time since the boot"),
    *STAT_FIELDS,
)


class SystemCollector:
    def __init__(self, options: Options, proc: Path = Path("/proc")) -> None:
        self.proc = proc

    def open(self) -> None: ...

    def close(self) -> None: ...

    def read(self) -> dict[str, Sample]:
        *loads, threads, _ = (self.proc / "loadavg").read_text().split()
        uptime = (self.proc / "uptime").read_text().partition(".")[0]
        values = (
            # The kernel always writes two digits after the point
            *(int(load.replace(".", "")) for load in loads),
            *(int(number) for number in threads.split("/")),
            int(uptime),
            *self.read_stat(),
        )
        return {"system": Sample(name="system", values=values)}

    def read_stat(self) -> tuple[int | None, ...]:
        numbers: dict[str, int | None] = {field.name: None for field in STAT_FIELDS}
        for line in (self.proc / "stat").read_text().splitlines():
            name, _, rest = line.partition(" ")
            if name in numbers:
                # The interrupt line has the total first and then a count for each interrupt
                numbers[name] = int(rest.split(maxsplit=1)[0])
        return tuple(numbers.values())


SYSTEM = CollectorSpec(
    name="system",
    interval=60,
    fields=FIELDS,
    create=SystemCollector,
    # There are no reset fields. The totals start again only at a boot, and the boot ID shows that.
)
