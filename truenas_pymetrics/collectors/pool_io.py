from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from functools import partial
import os
from pathlib import Path
from typing import TYPE_CHECKING

from truenas_pylibzfs import open_handle

from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Options, Sample, Values

if TYPE_CHECKING:
    from truenas_pylibzfs.libzfs_types import ZFS, ZFSPool, struct_vdev, struct_vdev_stats, struct_zpool_iostat

__all__ = (
    "BLOCK_DEVICES",
    "FIELDS",
    "FIRST_BUCKET",
    "HISTOGRAMS",
    "LAST_BUCKET",
    "POOL_IO",
    "RESET_FIELDS",
    "VDEV_IO",
    "PoolIOCollector",
    "add_pool",
    "add_vdevs",
    "group_buckets",
    "histogram_fields",
    "pool_fragmentation",
    "read_iostat",
    "read_values",
    "vdev_name",
    "vdevs_by_kind",
)

BLOCK_DEVICES = Path("/sys/class/block")

# Bucket i of ZFS has the requests that took at least 2^i ns and less than 2^(i+1) ns. The ones up to the first bucket
# and the ones from the last bucket on are added up, because few requests are that fast or that slow.
FIRST_BUCKET = 14
LAST_BUCKET = 29
HISTOGRAMS = {
    "rd_total": ("vdev_tot_r_lat_histo", "Reads that took at least {} µs, with the wait in the queue of ZFS"),
    "wr_total": ("vdev_tot_w_lat_histo", "Writes that took at least {} µs, with the wait in the queue of ZFS"),
    "rd_disk": ("vdev_disk_r_lat_histo", "Reads that took at least {} µs in the disk"),
    "wr_disk": ("vdev_disk_w_lat_histo", "Writes that took at least {} µs in the disk"),
}


def histogram_fields(name: str, description: str) -> Iterator[Field]:
    for bucket in range(FIRST_BUCKET, LAST_BUCKET + 1):
        limit = 0 if bucket == FIRST_BUCKET else 2**bucket // 1000
        yield Field(name=f"{name}_{limit}us", kind="total", unit="requests", description=description.format(limit))


FIELDS = (
    Field(name="rd_ios", kind="total", unit="requests", description="Reads from all disks"),
    Field(name="wr_ios", kind="total", unit="requests", description="Writes to all disks, with parity and copies"),
    Field(name="rd_bytes", kind="total", unit="B", description="Data read from all disks"),
    Field(name="wr_bytes", kind="total", unit="B", description="Data written to all disks, with parity and copies"),
    Field(name="allocated", kind="gauge", unit="B", description="Space in use, with the parity"),
    Field(name="size", kind="gauge", unit="B", description="Size, with the parity"),
    Field(name="fragmentation", kind="gauge", unit="%", description="Fragmentation of the free space"),
    *(field for name, (_, description) in HISTOGRAMS.items() for field in histogram_fields(name, description)),
)
RESET_FIELDS = tuple(field.name for field in FIELDS if field.kind == "total")


def group_buckets(histogram: list[int]) -> Values:
    first, last = FIRST_BUCKET + 1, LAST_BUCKET
    return sum(histogram[:first]), *histogram[first:last], sum(histogram[last:])


def pool_fragmentation(vdevs: Iterable[struct_vdev]) -> int | None:
    """Return the fragmentation of a pool, as zpool list shows it. In the totals of a pool, ZFS always has 0 for it."""
    size = fragmented = 0
    for vdev in vdevs:
        assert vdev.stats is not None
        if vdev.stats.fragmentation is None:
            return None
        size += vdev.stats.space
        fragmented += vdev.stats.space * vdev.stats.fragmentation
    return fragmented // size if size else None


def read_values(
    stats: struct_vdev_stats, extended: dict[str, int | list[int]] | None, fragmentation: int | None
) -> Values:
    values: list[int | None] = [
        stats.ops_read,
        stats.ops_write,
        stats.bytes_read,
        stats.bytes_write,
        stats.allocated,
        stats.space,
        fragmentation,
    ]
    for source, _ in HISTOGRAMS.values():
        histogram = None if extended is None else extended.get(source)
        if isinstance(histogram, list):
            values.extend(group_buckets(histogram))
        else:
            values.extend([None] * (LAST_BUCKET - FIRST_BUCKET + 1))
    return tuple(values)


def vdev_name(vdev: struct_vdev) -> str:
    """Return the name of a vdev. For a vdev that is one disk, ZFS has only the name or the UUID of a partition."""
    if vdev.children or vdev.path is None:
        return vdev.name
    device = BLOCK_DEVICES / os.path.basename(os.path.realpath(vdev.path))
    if not device.exists():
        return vdev.name
    device = device.resolve()
    return device.parent.name if (device / "partition").exists() else device.name


def vdevs_by_kind(iostat: struct_zpool_iostat) -> dict[str, tuple[struct_vdev, ...]]:
    support = iostat.support_vdevs
    return {
        "data": iostat.storage_vdevs,
        "special": support.special,
        "dedup": support.dedup,
        "log": support.log,
        "cache": support.cache,
    }


def read_iostat(pool: ZFSPool) -> struct_zpool_iostat | None:
    try:
        return pool.iostat(extended=True)
    except FileNotFoundError:
        # The pool was exported after ZFS listed it
        return None


def add_pool(pool: ZFSPool, samples: dict[str, Sample]) -> bool:
    iostat = read_iostat(pool)
    if iostat is not None:
        samples[str(iostat.guid)] = Sample(
            name=iostat.name,
            values=read_values(iostat.stats, iostat.stats_ex, pool_fragmentation(iostat.storage_vdevs)),
        )
    return True


def add_vdevs(pool: ZFSPool, samples: dict[str, Sample]) -> bool:
    iostat = read_iostat(pool)
    if iostat is not None:
        for kind, vdevs in vdevs_by_kind(iostat).items():
            for vdev in vdevs:
                assert vdev.stats is not None
                # A cache vdev has no metaslabs, and ZFS has 0 for its fragmentation
                fragmentation = None if kind == "cache" else vdev.stats.fragmentation
                samples[str(vdev.guid)] = Sample(
                    name=f"{iostat.name}/{kind}/{vdev_name(vdev)}",
                    values=read_values(vdev.stats, vdev.stats_ex, fragmentation),
                )
    return True


class PoolIOCollector:
    """Reads the totals of ZFS for each pool. add makes the samples of one pool."""

    def __init__(self, add: Callable[[ZFSPool, dict[str, Sample]], bool], options: Options) -> None:
        self.add = add
        self.zfs: ZFS | None = None

    def open(self) -> None:
        self.zfs = open_handle()

    def close(self) -> None:
        self.zfs = None

    def read(self) -> dict[str, Sample]:
        assert self.zfs is not None
        samples: dict[str, Sample] = {}
        self.zfs.iter_pools(callback=self.add, state=samples)
        return samples


POOL_IO = CollectorSpec(
    name="pool_io",
    interval=60,
    fields=FIELDS,
    create=partial(PoolIOCollector, add_pool),
    reset_fields=RESET_FIELDS,
    runs_in="thread",
    # A user cannot know the GUID, and the pools of a system always have different names
    exported_as="name",
)
VDEV_IO = CollectorSpec(
    name="vdev_io",
    interval=60,
    fields=FIELDS,
    create=partial(PoolIOCollector, add_vdevs),
    reset_fields=RESET_FIELDS,
    runs_in="thread",
)
