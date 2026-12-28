from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
import socket
import sys
import threading
import time

import pytest

from tests.specs import DISK, T0, TEMPERATURE, sample
from truenas_pymetrics.exporters import graphite as module
from truenas_pymetrics.exporters.graphite import Graphite, GraphiteConfig
from truenas_pymetrics.exporters.spec import Rows

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="The state of a connection needs Linux")

BATCH = (
    Rows(ts=T0, collector=DISK, samples={"{serial}A.1 b": sample(2**63, None), "nvme-0": sample(0, 7)}),
    Rows(ts=T0, collector=TEMPERATURE, samples={"ä/b": sample(None), "c": sample(-3)}),
)


class Server:
    """A TCP server that gives each connection to a handler."""

    def __init__(self) -> None:
        self.socket = socket.create_server(("127.0.0.1", 0))
        self.port: int = self.socket.getsockname()[1]
        self.received: list[bytes] = []
        self.handler: Callable[[socket.socket], object] = self.read_all
        threading.Thread(target=self.run, daemon=True).start()

    def run(self) -> None:
        while True:
            try:
                connection = self.socket.accept()[0]
            except OSError:
                return
            with connection:
                self.handler(connection)

    def read_all(self, connection: socket.socket) -> None:
        data = b""
        while part := connection.recv(65536):
            data += part
        self.received.append(data)


@pytest.fixture
def server() -> Iterator[Server]:
    server = Server()
    yield server
    server.socket.close()


def exporter(port: int, prefix: str = "truenas", namespace: str = "nas1") -> Graphite:
    return Graphite(GraphiteConfig(name="test", host="127.0.0.1", port=port, prefix=prefix, namespace=namespace))


def test_the_format(server: Server) -> None:
    exporter(server.port).send(BATCH)
    assert server.received == [
        (
            f"truenas.nas1.disk._serial_A_1_b.reads {2**63} {T0}\n"
            f"truenas.nas1.disk.nvme-0.reads 0 {T0}\n"
            f"truenas.nas1.disk.nvme-0.queue 7 {T0}\n"
            f"truenas.nas1.disktemp.c.queue -3 {T0}\n"
        ).encode()
    ]


def test_a_collector_can_send_the_names_of_its_entities() -> None:
    pools = replace(TEMPERATURE, exported_as="name")
    rows = Rows(ts=T0, collector=pools, samples={"1234": replace(sample(5), name="my tank")})
    assert exporter(1).format([rows]) == f"truenas.nas1.disktemp.my_tank.queue 5 {T0}\n".encode()


@pytest.mark.parametrize(
    ("prefix", "namespace", "path"),
    [
        ("", "nas1", "nas1."),
        ("a.b", "nas 1.lab", "a.b.nas_1.lab."),
        ("a.", ".nas..1", "a.nas.1."),
        ("a;b=c", "näs\n1", "a_b_c.n_s_1."),
    ],
)
def test_the_start_of_the_path(prefix: str, namespace: str, path: str) -> None:
    assert exporter(1, prefix, namespace).path == path


def test_each_batch_has_its_own_connection(server: Server) -> None:
    graphite = exporter(server.port)
    graphite.send(BATCH)
    graphite.send(BATCH[1:])
    assert [len(data.splitlines()) for data in server.received] == [4, 1]


def test_a_refused_connection() -> None:
    with socket.create_server(("127.0.0.1", 0)) as unused:
        port = unused.getsockname()[1]
    with pytest.raises(ConnectionRefusedError):
        exporter(port).send(BATCH)


def test_a_server_that_stops_reading(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "TIMEOUT", 0.2)
    release = threading.Event()
    server.handler = lambda connection: release.wait(10)
    large = Rows(ts=T0, collector=DISK, samples={f"disk {number}": sample(1, 1) for number in range(200_000)})
    # The small batch fits into the buffers of the kernel, and the large one does not
    for batch in (BATCH, [large]):
        begin = time.monotonic()
        with pytest.raises(TimeoutError):
            exporter(server.port).send(batch)
        assert time.monotonic() - begin < 1.5
    release.set()


def test_a_server_that_answers_and_never_ends(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "TIMEOUT", 0.2)

    def talk(connection: socket.socket) -> None:
        try:
            while True:
                connection.sendall(b"x" * 100)
                time.sleep(0.01)
        except OSError:
            pass

    server.handler = talk
    with pytest.raises(TimeoutError):
        exporter(server.port).send(BATCH)


def test_a_server_that_ends_before_it_has_read_the_batch(server: Server) -> None:
    server.handler = lambda connection: connection.recv(10)
    with pytest.raises(ConnectionError):
        exporter(server.port).send(BATCH)


def test_a_server_that_ends_before_the_batch_arrives(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    connect = socket.create_connection

    def connect_slowly(address: tuple[str, int], timeout: float) -> socket.socket:
        connection = connect(address, timeout)
        time.sleep(0.05)
        return connection

    server.handler = lambda connection: None
    monkeypatch.setattr("socket.create_connection", connect_slowly)
    with pytest.raises(OSError):
        exporter(server.port).send(BATCH)


def test_the_rows_are_accepted_only_when_the_kernel_says_so(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    """On the loopback interface the answer to the rows is never late, so this test gives it."""
    answers = [bytes([9]), bytes([9]), bytes([module.TCP_CLOSE]), 104]
    monkeypatch.setattr(socket.socket, "getsockopt", lambda *args: answers.pop(0))
    with pytest.raises(ConnectionResetError):
        exporter(server.port).send(BATCH)
    assert not answers
