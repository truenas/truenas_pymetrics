from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from functools import partial
import os
import threading
import time

from truenas_pydisk.block import read_geometry
from truenas_pydisk.constants import ZFS_FREEBSD_PARTITION_GUID, ZFS_LINUX_PARTITION_GUID
from truenas_pydisk.gpt import read_gpt
from truenas_pydisk.info import build_identifier, join_serial_lunid, list_disks, read_identity

__all__ = ("DiskKeys", "no_uuid", "read_zfs_partition_uuid")


def read_zfs_partition_uuid(name: str) -> str | None:
    """Return the UUID of the ZFS partition of a disk. This reads the disk, so it can block for a long time."""
    fd = os.open(f"/dev/{name}", os.O_RDONLY | os.O_CLOEXEC)
    try:
        table = read_gpt(fd, read_geometry(fd).logical_block_size)
    finally:
        os.close(fd)
    if table is not None:
        for partition in table.partitions:
            if partition.type_guid in (ZFS_LINUX_PARTITION_GUID, ZFS_FREEBSD_PARTITION_GUID):
                return partition.unique_guid
    return None


def no_uuid() -> None:
    return None


class DiskKeys:
    """The key and the current name of each disk.

    The history of a disk belongs to its key, because names such as sda can change at each boot. The key comes from the
    serial and the lunid. A disk without a serial, or one that shares them with another disk, needs the UUID of its ZFS
    partition. Threads read these, and such a disk has no key until its answer is there."""

    def __init__(self, read_uuid: Callable[[str], str | None] = read_zfs_partition_uuid) -> None:
        self.read_uuid = read_uuid
        self.changed = threading.Condition()
        self.refreshes = 0
        self.keys: dict[str, str] = {}
        self.wanted: frozenset[str] = frozenset()
        self.uuids: dict[str, str | None] = {}
        # The names whose read has not ended. A second read of a disk that does not answer would only hang too.
        self.reading: set[str] = set()

    def refresh(self) -> None:
        """Read the identities of all disks again."""
        found = {name: read_identity(name) for name in list_disks()}
        shared = Counter(identity for identity in found.values() if identity[0])
        keys = {}
        wanted = set()
        for name, (serial, lunid) in found.items():
            if serial and shared[serial, lunid] == 1:
                keys[name] = build_identifier(name, join_serial_lunid(serial, lunid), serial, no_uuid)
            else:
                wanted.add(name)
        with self.changed:
            self.refreshes += 1
            self.keys = keys
            self.wanted = frozenset(wanted)
            self.uuids = {}
            for name in wanted - self.reading:
                self.start_read(name)

    def start_read(self, name: str) -> None:
        self.reading.add(name)
        threading.Thread(target=self.read, args=(name, self.refreshes), name=f"identity-{name}", daemon=True).start()

    def read(self, name: str, refresh: int) -> None:
        uuid = None
        try:
            uuid = self.read_uuid(name)
        except Exception:
            # A disk that cannot be read has no better key than its name
            pass
        finally:
            with self.changed:
                self.reading.discard(name)
                if refresh == self.refreshes:
                    self.uuids[name] = uuid
                elif name in self.wanted:
                    # The answer can be from the disk that had this name before
                    self.start_read(name)
                self.changed.notify_all()

    def wait(self, seconds: float) -> None:
        """Wait until all disks have a key, but not longer than the given time."""
        end = time.monotonic() + seconds
        with self.changed:
            while len(self.uuids) < len(self.wanted) and (left := end - time.monotonic()) > 0:
                self.changed.wait(left)

    def current(self) -> dict[str, str]:
        """Return the key of each disk by its name. A disk whose key is not known yet is missing."""
        with self.changed:
            shared = Counter(uuid for uuid in self.uuids.values() if uuid)
            result = dict(self.keys)
            for name, uuid in self.uuids.items():
                # A copied disk can have the same UUID as the original
                unique = uuid if uuid is not None and shared[uuid] == 1 else None
                result[name] = build_identifier(name, None, None, partial(str, unique) if unique else no_uuid)
        return result
