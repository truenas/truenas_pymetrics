from __future__ import annotations

from typing import TYPE_CHECKING

from truenas_pylibzfs import ZFSProperty, ZPOOLProperty, open_handle

from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Options, Sample

if TYPE_CHECKING:
    from truenas_pylibzfs.libzfs_types import ZFS, ZFSPool, ZFSResource

__all__ = ("FIELDS", "POOL_USAGE", "PoolUsageCollector", "add_pool", "add_usage")

FIELDS = (
    Field(name="used", kind="gauge", unit="B", description="Space that the datasets of the pool use"),
    Field(name="available", kind="gauge", unit="B", description="Space that the datasets of the pool can still use"),
)


def add_pool(pool: ZFSPool, names: dict[str, str]) -> bool:
    guid = pool.get_properties(properties={ZPOOLProperty.GUID}).guid
    assert guid is not None
    names[str(guid.value)] = pool.name
    return True


def add_usage(root: ZFSResource, usage: dict[str, tuple[int, int]]) -> bool:
    data = root.get_properties(properties={ZFSProperty.USED, ZFSProperty.AVAILABLE})
    assert data.used is not None and isinstance(data.used.value, int)
    assert data.available is not None and isinstance(data.available.value, int)
    usage[root.name] = data.used.value, data.available.value
    return True


class PoolUsageCollector:
    def __init__(self, options: Options) -> None:
        self.zfs: ZFS | None = None

    def open(self) -> None:
        self.zfs = open_handle()

    def close(self) -> None:
        self.zfs = None

    def read(self) -> dict[str, Sample]:
        assert self.zfs is not None
        names: dict[str, str] = {}
        usage: dict[str, tuple[int, int]] = {}
        self.zfs.iter_pools(callback=add_pool, state=names)
        self.zfs.iter_root_filesystems(callback=add_usage, state=usage)
        # ZFS leaves out the root dataset of a pool whose I/O is suspended
        return {guid: Sample(name=name, values=usage.get(name, (None, None))) for guid, name in names.items()}


POOL_USAGE = CollectorSpec(
    name="pool_usage",
    interval=300,
    fields=FIELDS,
    create=PoolUsageCollector,
    runs_in="early",
    # A user cannot know the GUID, and the pools of a system always have different names
    exported_as="name",
)
