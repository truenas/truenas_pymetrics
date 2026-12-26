from __future__ import annotations

from dataclasses import fields
from typing import Any

import pytest
from truenas_pynetif.address import LinkInfo, LinkStats
from truenas_pynetif.ethtool import MACStats, NetlinkError

from truenas_pymetrics.collectors import Options, Sample
from truenas_pymetrics.collectors.net import FIELDS, NET, NetCollector


def link(index: int, count: int = 0, kind: str | None = None, port: bool = True, **more: Any) -> LinkInfo:
    stats = LinkStats(**{field.name: count + number for number, field in enumerate(fields(LinkStats))})
    parent = "0000:01:00.0" if port and kind is None else None
    return LinkInfo(index=index, flags=0, mtu=1500, operstate=6, kind=kind, parentdev=parent, stats=stats, **more)


def mac(count: int) -> MACStats:
    return MACStats(rx_packets=count, tx_packets=count + 1, rx_bytes=count + 2, tx_bytes=count + 3)


class FakeEthtool:
    def __init__(self) -> None:
        self.macs: dict[str, MACStats | Exception] = {}
        self.asked: list[str] = []
        self.speeds: list[str] = []

    def connect(self) -> None: ...

    def close(self) -> None: ...

    def get_mac_stats(self, name: str) -> MACStats | None:
        self.asked.append(name)
        answer = self.macs.get(name)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def get_link_modes(self, name: str) -> dict[str, int]:
        self.speeds.append(name)
        if name.startswith("br"):
            raise NetlinkError("Operation not supported")
        return {"speed": 100000}


class Bench:
    def __init__(self, *ignored: str) -> None:
        self.links: dict[str, LinkInfo] = {}
        self.ethtool = FakeEthtool()
        options = Options(ignore_interfaces=frozenset(ignored))
        self.collector = NetCollector(options, lambda: self.links, lambda: self.ethtool)  # type: ignore[arg-type,return-value]
        self.collector.open()

    def read(self) -> dict[str, dict[str, int | None]]:
        self.samples = self.collector.read()
        return {name: named(sample) for name, sample in self.samples.items()}


def named(sample: Sample) -> dict[str, int | None]:
    return {field.name: value for field, value in zip(FIELDS, sample.values, strict=True)}


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    now = [1000.0]
    monkeypatch.setattr("truenas_pymetrics.collectors.net.time.monotonic", lambda: now[0])
    return now


def test_the_fields_have_the_order_of_the_kernel() -> None:
    assert [field.name for field in FIELDS[:25]] == [field.name for field in fields(LinkStats)]
    assert len(FIELDS) == 31


def test_only_interfaces_of_the_user_are_shown() -> None:
    bench = Bench("eno1", "ntb0")
    names = {"eno1": None, "eno10": None, "ens9f1np1": None, "ntb0": None, "vethab": None, "bond0": "bond"}
    names |= {"br0": "bridge", "br-1234": "bridge", "vlan5": "vlan", "docker0": "bridge", "wg0": "wireguard"}
    bench.links = {name: link(number, kind=kind) for number, (name, kind) in enumerate(names.items(), 1)}
    bench.links["lo"] = link(99, port=False)
    assert set(bench.read()) == {"eno10", "ens9f1np1", "bond0", "br0", "vlan5"}


def test_a_port_without_mac_counters_has_the_traffic_of_the_stack(clock: list[float]) -> None:
    bench = Bench()
    bench.links = {"eno1": link(1, 100)}
    row = bench.read()["eno1"]
    assert [row[name] for name in ("rx_packets", "tx_packets", "rx_bytes", "tx_bytes", "rx_errors")] == [
        100,
        101,
        102,
        103,
        104,
    ]
    assert row["stack_rx_bytes"] is None
    assert (row["operstate"], row["speed"]) == (6, 100000)
    # The driver is asked only at the start and once each minute
    bench.read()
    assert bench.ethtool.asked == bench.ethtool.speeds == ["eno1"]
    clock[0] += 60
    bench.read()
    assert bench.ethtool.asked == bench.ethtool.speeds == ["eno1"] * 2


def test_a_port_with_mac_counters_includes_rdma(clock: list[float]) -> None:
    bench = Bench()
    bench.links = {"ens9": link(1, 100)}
    bench.ethtool.macs["ens9"] = mac(9000)
    for _ in range(3):
        row = bench.read()["ens9"]
    assert [row[name] for name in ("rx_packets", "tx_packets", "rx_bytes", "tx_bytes")] == [9000, 9001, 9002, 9003]
    assert [row[f"stack_{name}"] for name in ("rx_packets", "tx_packets", "rx_bytes", "tx_bytes")] == [
        100,
        101,
        102,
        103,
    ]
    assert row["rx_errors"] == 104
    assert bench.ethtool.asked == ["ens9"] * 3


def test_a_mac_request_that_fails_gives_no_traffic(clock: list[float]) -> None:
    bench = Bench()
    bench.links = {"ens9": link(1, 100), "eno1": link(2, 5)}
    bench.ethtool.macs = {"ens9": mac(9000), "eno1": NetlinkError("busy")}
    bench.read()
    bench.ethtool.macs["ens9"] = NetlinkError("busy")
    rows = bench.read()
    assert [rows["ens9"][name] for name in ("rx_packets", "rx_bytes", "tx_bytes")] == [None] * 3
    assert rows["ens9"]["stack_rx_bytes"] == 102
    assert rows["eno1"]["rx_bytes"] == 7
    bench.ethtool.macs["ens9"] = mac(9500)
    assert bench.read()["ens9"]["rx_bytes"] == 9502


def test_a_card_that_is_replaced_by_one_without_mac_counters(clock: list[float]) -> None:
    bench = Bench()
    bench.links = {"ens9": link(1, 100)}
    bench.ethtool.macs["ens9"] = mac(9000)
    bench.read()
    bench.links = {"ens9": link(7, 3)}
    del bench.ethtool.macs["ens9"]
    row = bench.read()["ens9"]
    assert (row["rx_bytes"], row["stack_rx_bytes"]) == (5, None)
    assert "stack_rx_bytes" in NET.source_fields


def test_a_bond_adds_up_the_mac_counters_of_its_members(clock: list[float]) -> None:
    # One member is hidden from the user, and it still counts
    bench = Bench("ens2")
    bench.links = {"bond0": link(5, 50, kind="bond"), "ens1": link(1, 10, master=5), "ens2": link(2, 20, master=5)}
    bench.links["eno1"] = link(3, 30)
    bench.ethtool.macs = {"ens1": mac(1000), "ens2": mac(2000)}
    rows = bench.read()
    assert (rows["bond0"]["rx_packets"], rows["bond0"]["rx_bytes"]) == (3000, 3004)
    assert (rows["bond0"]["stack_rx_packets"], rows["bond0"]["rx_errors"]) == (50, 54)
    assert bench.samples["bond0"].parts == ("ens1", "ens2")
    assert "ens2" not in rows
    bench.ethtool.macs["ens2"] = NetlinkError("busy")
    assert bench.read()["bond0"]["rx_bytes"] is None
    # A member without MAC counters adds the ones of the stack
    del bench.ethtool.macs["ens2"]
    assert bench.read()["bond0"]["rx_packets"] == 1020
    bench.links["ens2"] = link(2, 20)
    assert bench.read()["bond0"]["rx_packets"] == 1000
    assert list(bench.samples["bond0"].parts) == ["ens1"]


def test_a_bond_without_mac_counters_has_the_values_of_the_kernel() -> None:
    bench = Bench()
    bench.links = {"bond0": link(5, 50, kind="bond"), "eno1": link(1, 10, master=5)}
    row = bench.read()["bond0"]
    assert (row["rx_packets"], row["stack_rx_packets"]) == (50, None)
    assert bench.samples["bond0"].parts == ()


def test_a_bridge_has_no_speed() -> None:
    bench = Bench()
    bench.links = {"br0": link(1, kind="bridge")}
    assert bench.read()["br0"]["speed"] is None
    assert bench.ethtool.asked == []
