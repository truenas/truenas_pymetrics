from __future__ import annotations

from collections.abc import Callable
from dataclasses import fields
from functools import partial
import time

from truenas_pynetif.address import LinkInfo, LinkStats, get_links, netlink_route
from truenas_pynetif.ethtool import EthtoolNetlink, NetlinkError
from truenas_pynetif.utils import INTERNAL_INTERFACES

from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Options, Peak, Sample, Values
from truenas_pymetrics.rates import field_rate

__all__ = (
    "FIELDS",
    "NET",
    "OTHER_COUNTERS",
    "PORT_REFRESH",
    "SKIPPED_PREFIXES",
    "STACK_FIELDS",
    "TRAFFIC",
    "USER_KINDS",
    "NetCollector",
    "is_port",
    "read_links",
)

TRAFFIC = ("rx_packets", "tx_packets", "rx_bytes", "tx_bytes")
STACK_FIELDS = tuple(f"stack_{name}" for name in TRAFFIC)
# The other counters come only from the network stack
OTHER_COUNTERS = tuple(field.name for field in fields(LinkStats) if field.name not in TRAFFIC)

FIELDS = (
    Field(name="rx_packets", kind="total", unit="packets", description="Packets received, with RDMA"),
    Field(name="tx_packets", kind="total", unit="packets", description="Packets sent, with RDMA"),
    Field(name="rx_bytes", kind="total", unit="B", description="Data received, with RDMA"),
    Field(name="tx_bytes", kind="total", unit="B", description="Data sent, with RDMA"),
    Field(name="rx_errors", kind="total", unit="packets", description="Received packets with errors"),
    Field(name="tx_errors", kind="total", unit="packets", description="Packets that were not sent because of errors"),
    Field(name="rx_dropped", kind="total", unit="packets", description="Received packets that were dropped"),
    Field(
        name="tx_dropped", kind="total", unit="packets", description="Packets that were dropped before they were sent"
    ),
    Field(name="multicast", kind="total", unit="packets", description="Multicast packets received"),
    Field(name="collisions", kind="total", unit="packets", description="Collisions"),
    Field(name="rx_length_errors", kind="total", unit="packets", description="Received packets with a wrong length"),
    Field(name="rx_over_errors", kind="total", unit="packets", description="Packets that the card had no room for"),
    Field(name="rx_crc_errors", kind="total", unit="packets", description="Received packets with a wrong checksum"),
    Field(name="rx_frame_errors", kind="total", unit="packets", description="Received packets with a wrong alignment"),
    Field(name="rx_fifo_errors", kind="total", unit="packets", description="Errors of the receive queue"),
    Field(name="rx_missed_errors", kind="total", unit="packets", description="Packets that the system missed"),
    Field(name="tx_aborted_errors", kind="total", unit="packets", description="Sent packets that were aborted"),
    Field(name="tx_carrier_errors", kind="total", unit="packets", description="Packets not sent for lack of a link"),
    Field(name="tx_fifo_errors", kind="total", unit="packets", description="Errors of the send queue"),
    Field(name="tx_heartbeat_errors", kind="total", unit="packets", description="Heartbeat errors"),
    Field(name="tx_window_errors", kind="total", unit="packets", description="Late collisions"),
    Field(name="rx_compressed", kind="total", unit="packets", description="Compressed packets received"),
    Field(name="tx_compressed", kind="total", unit="packets", description="Compressed packets sent"),
    Field(name="rx_nohandler", kind="total", unit="packets", description="Packets that no protocol wanted"),
    Field(name="rx_otherhost_dropped", kind="total", unit="packets", description="Packets for another system"),
    Field(name="stack_rx_packets", kind="total", unit="packets", description="rx_packets without RDMA"),
    Field(name="stack_tx_packets", kind="total", unit="packets", description="tx_packets without RDMA"),
    Field(name="stack_rx_bytes", kind="total", unit="B", description="rx_bytes without RDMA"),
    Field(name="stack_tx_bytes", kind="total", unit="B", description="tx_bytes without RDMA"),
    Field(name="operstate", kind="gauge", unit="", description="Link state of the kernel, where 6 is up"),
    Field(name="speed", kind="gauge", unit="Mbit/s", description="Speed of the link"),
)

USER_KINDS = frozenset({"bond", "bridge", "vlan"})
# Docker makes a bridge with this prefix for each app network
SKIPPED_PREFIXES = (*INTERNAL_INTERFACES, "br-")
# How often the speed is read, and how often each port is asked if it has MAC counters
PORT_REFRESH = 60.0


def read_links() -> dict[str, LinkInfo]:
    """Return all interfaces with their counters.

    An interrupted answer leaves its rest in the socket, so each read has a new one."""
    with netlink_route() as sock:
        return get_links(sock, stats=True)


def is_port(link: LinkInfo) -> bool:
    """Tell if an interface is a physical port."""
    return link.kind is None and link.parentdev is not None


class NetCollector:
    """Reads the counters of physical ports, bonds, bridges and VLANs.

    RDMA traffic does not go through the network stack. When the driver gives the counters of the MAC, the traffic
    comes from there, and the counters of the stack go into fields of their own."""

    def __init__(
        self,
        options: Options,
        links: Callable[[], dict[str, LinkInfo]] = read_links,
        ethtool: Callable[[], EthtoolNetlink] = EthtoolNetlink,
    ) -> None:
        self.ignored = options.ignore_interfaces
        self.links = links
        self.create_ethtool = ethtool
        self.ethtool: EthtoolNetlink | None = None
        self.speeds: dict[int, int | None] = {}
        # The ports whose driver gives the counters of the MAC, by the interface index
        self.mac_ports: set[int] = set()
        self.refresh_at = 0.0

    def open(self) -> None:
        self.ethtool = self.create_ethtool()
        self.ethtool.connect()
        self.refresh_at = 0.0

    def close(self) -> None:
        if self.ethtool is not None:
            self.ethtool.close()
            self.ethtool = None

    def read(self) -> dict[str, Sample]:
        links = self.links()
        shown = {
            name: link
            for name, link in links.items()
            if (link.kind in USER_KINDS or is_port(link))
            and not name.startswith(SKIPPED_PREFIXES)
            and name not in self.ignored
        }
        now = time.monotonic()
        refresh = now >= self.refresh_at
        if refresh:
            self.refresh_at = now + PORT_REFRESH
        # A bond needs the traffic of all its members, also of one that is not shown
        bonds = {link.index for link in shown.values() if link.kind == "bond"}
        traffic: dict[str, Values] = {}
        for name, link in links.items():
            if is_port(link) and (name in shown or link.master in bonds):
                traffic[name] = self.port_traffic(name, link, refresh)

        samples = {}
        for name, link in shown.items():
            assert link.stats is not None
            if refresh or link.index not in self.speeds:
                self.speeds[link.index] = self.read_speed(name)
            stack: Values = tuple(getattr(link.stats, field) for field in TRAFFIC)
            shown_traffic = traffic.get(name, stack)
            parts: tuple[str, ...] = ()
            has_mac = link.index in self.mac_ports
            if link.kind == "bond":
                members = {member: port for member, port in links.items() if port.master == link.index}
                if any(port.index in self.mac_ports for port in members.values()):
                    has_mac, parts = True, tuple(sorted(members))
                    shown_traffic = self.add_up(members, traffic)
            others = tuple(getattr(link.stats, field) for field in OTHER_COUNTERS)
            samples[name] = Sample(
                name=name,
                values=(
                    *shown_traffic,
                    *others,
                    *(stack if has_mac else (None,) * len(TRAFFIC)),
                    link.operstate,
                    self.speeds[link.index],
                ),
                parts=parts,
            )
        present = {link.index for link in links.values()}
        self.mac_ports &= present
        self.speeds = {index: speed for index, speed in self.speeds.items() if index in present}
        return samples

    def port_traffic(self, name: str, link: LinkInfo, refresh: bool) -> Values:
        """Return the traffic of a port.

        When a port that has MAC counters does not answer, the values are None. The counters of the stack are much
        lower, so they would look like a reset and then like a large peak."""
        assert link.stats is not None
        stack = tuple(getattr(link.stats, field) for field in TRAFFIC)
        known = link.index in self.mac_ports
        if not known and not refresh and link.index in self.speeds:
            return stack
        try:
            assert self.ethtool is not None
            mac = self.ethtool.get_mac_stats(name)
        except (NetlinkError, OSError):
            return (None,) * len(TRAFFIC) if known else stack
        if mac is None:
            self.mac_ports.discard(link.index)
            return stack
        self.mac_ports.add(link.index)
        return tuple(getattr(mac, field) for field in TRAFFIC)

    def add_up(self, members: dict[str, LinkInfo], traffic: dict[str, Values]) -> Values:
        """Return the traffic of a bond. The kernel adds up only the counters of the stack."""
        rows = []
        for name, link in members.items():
            assert link.stats is not None
            rows.append(traffic.get(name) or tuple(getattr(link.stats, field) for field in TRAFFIC))
        return tuple(None if None in column else sum(value or 0 for value in column) for column in zip(*rows))

    def read_speed(self, name: str) -> int | None:
        assert self.ethtool is not None
        try:
            return self.ethtool.get_link_modes(name)["speed"]
        except (NetlinkError, OSError):
            # Bridges have no speed, and an interface can be gone since the links were read
            return None


NET = CollectorSpec(
    name="net",
    interval=5,
    fields=FIELDS,
    create=NetCollector,
    peaks=(
        Peak(name="rx_peak", unit="B/s", description="Highest receive rate, with RDMA", rate=partial(field_rate, 2)),
        Peak(name="tx_peak", unit="B/s", description="Highest send rate, with RDMA", rate=partial(field_rate, 3)),
    ),
    reset_fields=TRAFFIC + STACK_FIELDS,
    source_fields=("stack_rx_bytes",),
    # The kernel needs its RTNL lock for the answer, and a driver can hold that lock for many seconds
    runs_in="thread",
)
