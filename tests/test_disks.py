from __future__ import annotations

from collections.abc import Callable
import threading
import time

import pytest

from truenas_pymetrics import disks
from truenas_pymetrics.disks import DiskKeys

type Identities = dict[str, tuple[str | None, str | None]]


@pytest.fixture
def system(monkeypatch: pytest.MonkeyPatch) -> Identities:
    """The disks that the system has. A test changes them."""
    identities: Identities = {}
    monkeypatch.setattr(disks, "list_disks", lambda: tuple(identities))
    monkeypatch.setattr(disks, "read_identity", lambda name: identities[name])
    return identities


def keys(system: Identities, read_uuid: Callable[[str], str | None]) -> dict[str, str]:
    found = DiskKeys(read_uuid)
    found.refresh()
    found.wait(5)
    return found.current()


def never(name: str) -> str | None:
    raise AssertionError(f"{name} was opened")


def test_a_disk_with_a_serial_is_never_opened(system: Identities) -> None:
    system.update(sda=("ABC", "5000"), sdb=("DEF", None), sdc=("GHI", "5000"))
    assert keys(system, never) == {
        "sda": "{serial_lunid}ABC_5000",
        "sdb": "{serial}DEF",
        "sdc": "{serial_lunid}GHI_5000",
    }


def test_a_disk_without_a_unique_serial_uses_its_zfs_partition(system: Identities) -> None:
    system.update(sda=(None, None), sdb=("SAME", "1"), sdc=("SAME", "1"), sdd=(None, "5000"))
    uuids = {"sda": "uuid-a", "sdb": "uuid-b", "sdc": None, "sdd": "uuid-d"}
    assert keys(system, uuids.__getitem__) == {
        "sda": "{uuid}uuid-a",
        "sdb": "{uuid}uuid-b",
        "sdc": "{devicename}sdc",
        "sdd": "{uuid}uuid-d",
    }


def test_copied_disks_and_unreadable_disks_have_only_their_name(system: Identities) -> None:
    system.update(sda=(None, None), sdb=(None, None), sdc=(None, None))

    def read(name: str) -> str:
        if name == "sdc":
            raise OSError
        return "copy"

    assert keys(system, read) == {"sda": "{devicename}sda", "sdb": "{devicename}sdb", "sdc": "{devicename}sdc"}


def test_the_key_follows_the_disk_when_two_names_change_places(system: Identities) -> None:
    system.update(sda=("ZIL", "1"), sdc=("DATA", "2"), sdd=(None, None))
    uuids = {"sdd": "uuid-d"}
    before = keys(system, uuids.__getitem__)
    system.update(sda=("DATA", "2"), sdc=("ZIL", "1"))
    after = keys(system, uuids.__getitem__)
    assert (before["sda"], before["sdc"]) == (after["sdc"], after["sda"])


def test_a_disk_that_hangs_has_no_key_and_is_opened_one_time(system: Identities) -> None:
    system.update(sda=("ABC", "5000"), sdb=(None, None), sdc=(None, None))
    release = threading.Event()
    opened = []

    def read(name: str) -> str | None:
        opened.append(name)
        if name == "sdb":
            release.wait(10)
        return f"uuid-{name}"

    found = DiskKeys(read)
    begin = time.monotonic()
    found.refresh()
    found.wait(0.1)
    assert time.monotonic() - begin < 1
    assert found.current() == {"sda": "{serial_lunid}ABC_5000", "sdc": "{uuid}uuid-sdc"}
    found.refresh()
    found.wait(0.1)
    assert opened.count("sdb") == 1
    # The answer is from before the second refresh, so the disk is read again
    release.set()
    found.wait(5)
    assert found.current()["sdb"] == "{uuid}uuid-sdb"
    assert opened.count("sdb") == 2


def test_a_disk_that_is_gone_has_no_key(system: Identities) -> None:
    system.update(sda=(None, None), sdb=("ABC", "1"))
    found = DiskKeys(lambda name: "uuid")
    found.refresh()
    found.wait(5)
    system.clear()
    found.refresh()
    assert found.current() == {}
