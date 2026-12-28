from __future__ import annotations

import enum
from types import SimpleNamespace


class ZFSProperty(enum.Enum):
    USED = enum.auto()
    AVAILABLE = enum.auto()
    OBJSETID = enum.auto()


class ZPOOLProperty(enum.Enum):
    GUID = enum.auto()


class ZFSException(RuntimeError): ...


def not_replaced() -> None:
    raise NotImplementedError("The test must replace this function")


open_handle = not_replaced
kstat = SimpleNamespace(get_arcstats=not_replaced)
