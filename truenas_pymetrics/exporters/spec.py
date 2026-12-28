from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from truenas_pymetrics.collectors.spec import CollectorSpec, Sample

__all__ = ("INTERVALS", "Exporter", "ExporterConfig", "ExporterSpec", "Rows")

# With another interval, such as 35, most rows of the slower collectors would never be sent
INTERVALS = (5, 10, 15, 20, 30, 60, 300)


@dataclass(frozen=True, slots=True, kw_only=True)
class ExporterConfig:
    """The settings that all exporters have. Without a list of collectors, an exporter sends the rows of all."""

    name: str
    interval: int = 60
    collectors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Rows:
    """The rows of one collector at one time. A value that must not be sent is null."""

    ts: int
    collector: CollectorSpec
    samples: dict[str, Sample]


class Exporter(Protocol):
    """Sends rows to another system. send() raises an error when the rows did not arrive, and gets them again later."""

    def send(self, batch: Sequence[Rows]) -> None: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class ExporterSpec:
    """The description of an exporter. config is the class of its settings, which create gets."""

    name: str
    config: type[ExporterConfig]
    create: Callable[[Any], Exporter]
