from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol

from truenas_pymetrics.disks import DiskKeys

__all__ = ("Collector", "CollectorSpec", "Field", "Options", "Peak", "Sample", "Values")

type Values = tuple[int | None, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Field:
    """A value that a collector reads.

    A total only goes up until the kernel starts it again, and a gauge is a value at one moment. The kernel gives some
    totals with only 32 bits, and the daemon extends these to 64 bits."""

    name: str
    kind: Literal["total", "gauge"]
    unit: str
    description: str
    bits32: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class Peak:
    """The highest rate between two reads. Only the 5 minute and the 1 hour tables have peaks.

    rate gets the values of two reads and the seconds between them."""

    name: str
    unit: str
    description: str
    rate: Callable[[Values, Values, float], int | None]


@dataclass(frozen=True, slots=True, kw_only=True)
class Sample:
    """The current name of an entity and its values, in the order of the fields of its collector.

    parts names the entities whose totals are added up in this one. Its totals start again when the parts change."""

    name: str
    values: Values
    parts: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Options:
    """The settings that a collector can use, and the disks that the disk collector finds for the others.

    ups_host is empty on a system without a UPS."""

    ignore_interfaces: frozenset[str] = frozenset()
    ups_host: str = ""
    ups_port: int = 3493
    ups_identifier: str = "ups"
    disks: DiskKeys = field(default_factory=DiskKeys)


class Collector(Protocol):
    """Reads one source. read() gives the values for each key, exactly as the source has them."""

    def open(self) -> None: ...

    def read(self) -> dict[str, Sample]: ...

    def close(self) -> None: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class CollectorSpec:
    """The description of a collector.

    A lower value in a reset field means that the kernel started the totals again. A change between null and a value in
    a source field means that the totals now come from another counter, which is also a reset.

    A read in the main thread must not block. The other reads have their own thread. An early read can take up to 1
    minute, because it starts that long before its row is due.

    exported_as tells if an exporter gives the key or the name of an entity to the other system."""

    name: str
    interval: Literal[5, 60, 300]
    fields: tuple[Field, ...]
    create: Callable[[Options], Collector]
    peaks: tuple[Peak, ...] = ()
    reset_fields: tuple[str, ...] = ()
    source_fields: tuple[str, ...] = ()
    runs_in: Literal["main", "thread", "early"] = "main"
    exported_as: Literal["key", "name"] = "key"

    def index(self, field: str) -> int:
        return next(number for number, known in enumerate(self.fields) if known.name == field)
