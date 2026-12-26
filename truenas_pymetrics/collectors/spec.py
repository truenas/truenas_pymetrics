from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

__all__ = ("CollectorSpec", "Field", "Peak", "Sample")


@dataclass(frozen=True, slots=True, kw_only=True)
class Field:
    """A value that a collector reads.

    A total only goes up until the kernel starts it again, and a gauge is a value at one moment."""

    name: str
    kind: Literal["total", "gauge"]
    unit: str
    description: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Peak:
    """The highest rate between two reads. Only the 5 minute and the 1 hour tables have peaks."""

    name: str
    unit: str
    description: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CollectorSpec:
    name: str
    interval: Literal[5, 60, 300]
    fields: tuple[Field, ...]
    peaks: tuple[Peak, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Sample:
    """The current name of an entity and its values, in the order of the fields of its collector."""

    name: str
    values: tuple[int | None, ...]
