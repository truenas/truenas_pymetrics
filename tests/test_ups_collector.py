from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
import socket
import threading
import time

import pytest

from truenas_pymetrics.collectors import Options, Sample, ups
from truenas_pymetrics.collectors.ups import FIELDS, VARIABLES, UPSCollector, to_int

ANSWER = (Path(__file__).parent / "data/ups.txt").read_bytes()
SAMPLE = Sample(name="ups", values=(87_500, 1234, 27_100, 231_400, 1_700, 49_900, 229_800, 23_000, 31_200))


class Server:
    """A NUT server on this system. respond gets each connection after its question."""

    def __init__(self) -> None:
        self.socket = socket.create_server(("127.0.0.1", 0))
        self.respond: Callable[[socket.socket], object] = lambda connection: connection.sendall(ANSWER)
        self.questions: list[bytes] = []
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.run)
        self.thread.start()

    def run(self) -> None:
        while True:
            connection, _ = self.socket.accept()
            with connection:
                question = connection.recv(100)
                if self.stopped.is_set():
                    return
                self.questions.append(question)
                try:
                    self.respond(connection)
                except OSError:
                    # The collector does not wait for a late answer
                    pass

    def read(self, identifier: str = "ups") -> dict[str, Sample]:
        host, port = self.socket.getsockname()
        return UPSCollector(Options(ups_host=host, ups_port=port, ups_identifier=identifier)).read()

    def stop(self) -> None:
        self.stopped.set()
        socket.create_connection(self.socket.getsockname()).close()
        self.thread.join()
        self.socket.close()


@pytest.fixture
def server() -> Iterator[Server]:
    server = Server()
    yield server
    server.stop()


def test_all_values(server: Server) -> None:
    assert server.read() == {"ups": SAMPLE}
    assert server.questions == [b"LIST VAR ups\n"]
    assert len(FIELDS) == len(VARIABLES)


def test_values_that_the_ups_does_not_have_are_null(server: Server) -> None:
    answer = b'BEGIN LIST VAR a.b\nVAR a.b battery.charge "100"\nVAR a.b input.voltage "NA"\n'
    answer += b'VAR a.b device.model "A \\"new\\" UPS"\nVAR a.b ups.load ""\nEND LIST VAR a.b\n'
    server.respond = lambda connection: connection.sendall(answer)
    assert server.read("a.b") == {"ups": Sample(name="a.b", values=(100_000, *[None] * 8))}


def test_an_answer_in_small_parts(server: Server) -> None:
    def respond(connection: socket.socket) -> None:
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        for start in range(0, len(ANSWER), 50):
            connection.sendall(ANSWER[start : start + 50])
            time.sleep(0.001)

    server.respond = respond
    assert server.read() == {"ups": SAMPLE}


@pytest.mark.parametrize("error", ["UNKNOWN-UPS", "DATA-STALE", "DRIVER-NOT-CONNECTED"])
def test_no_row_after_an_error(server: Server, error: str) -> None:
    server.respond = lambda connection: connection.sendall(f"ERR {error}\n".encode())
    assert server.read() == {}
    # The next read works again
    server.respond = lambda connection: connection.sendall(ANSWER)
    assert server.read() == {"ups": SAMPLE}


def test_no_row_when_the_answer_is_not_complete(server: Server) -> None:
    server.respond = lambda connection: connection.sendall(ANSWER[:300])
    assert server.read() == {}


def test_a_server_that_does_not_answer_in_time(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    def respond_slowly(connection: socket.socket) -> None:
        for number in range(100):
            connection.sendall(ANSWER[number : number + 1])
            time.sleep(0.02)

    monkeypatch.setattr(ups, "LIMIT", 0.2)
    for respond in (lambda connection: time.sleep(0.5), respond_slowly):
        server.respond = respond
        begin = time.monotonic()
        assert server.read() == {}
        assert 0.15 < time.monotonic() - begin < 0.4


def test_no_row_without_a_server() -> None:
    assert UPSCollector(Options()).read() == {}
    with socket.create_server(("127.0.0.1", 0)) as closed:
        port = closed.getsockname()[1]
    assert UPSCollector(Options(ups_host="127.0.0.1", ups_port=port)).read() == {}


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("0", 0),
        ("-5.5", -5500),
        ("13.1234", 13123),
        (None, None),
        ("", None),
        ("nan", None),
        ("inf", None),
        ("1e30", None),
    ],
)
def test_to_int(text: str | None, value: int | None) -> None:
    assert to_int(text, 1000) == value
