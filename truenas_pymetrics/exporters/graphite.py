from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import os
import re
import socket
import time

from truenas_pymetrics.exporters.spec import ExporterConfig, ExporterSpec, Rows

__all__ = ("GRAPHITE", "TCP_CLOSE", "TCP_INFO", "TIMEOUT", "Graphite", "GraphiteConfig", "clean")

# How long one batch can take, in seconds
TIMEOUT = 10.0
# These are from Linux. Python on macOS does not have them.
TCP_INFO = 11
TCP_CLOSE = 7


@dataclass(frozen=True, slots=True, kw_only=True)
class GraphiteConfig(ExporterConfig):
    host: str
    port: int
    prefix: str
    namespace: str


def clean(text: str) -> str:
    """Replace the characters that have a meaning in a Graphite path."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", text)


class Graphite:
    """Sends the rows with the plaintext protocol of Graphite over TCP."""

    def __init__(self, config: GraphiteConfig) -> None:
        self.address = config.host, config.port
        parts = f"{config.prefix}.{config.namespace}".split(".")
        self.path = "".join(f"{clean(part)}." for part in parts if part)

    def send(self, batch: Sequence[Rows]) -> None:
        """Send the rows over a new connection and wait until the server closes it.

        The server closes it after the last row, which is the only sign that the rows arrived. Rows that are only in
        the buffer of the kernel are lost when the server stops. A firewall can also drop an idle connection without an
        error."""
        data = self.format(batch)
        end = time.monotonic() + TIMEOUT
        with socket.create_connection(self.address, TIMEOUT) as connection:
            connection.settimeout(self.time_left(end))
            connection.sendall(data)
            connection.shutdown(socket.SHUT_WR)
            self.wait_for_end(connection, end)

    def wait_for_end(self, connection: socket.socket, end: float) -> None:
        """Wait until the server closes the connection, and raise an error if it did not get all rows.

        A forwarder whose server is down closes the connection before the rows arrive, which looks the same at first.
        The kernel knows only after the answer to the rows if they were accepted, and then the state is TCP_CLOSE."""
        connection.settimeout(self.time_left(end))
        while connection.recv(4096):
            connection.settimeout(self.time_left(end))
        while connection.getsockopt(socket.IPPROTO_TCP, TCP_INFO, 1)[0] != TCP_CLOSE:
            time.sleep(min(0.01, self.time_left(end)))
        error = connection.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
        if error:
            raise OSError(error, os.strerror(error))

    def time_left(self, end: float) -> float:
        left = end - time.monotonic()
        if left <= 0:
            raise TimeoutError("timed out")
        return left

    def format(self, batch: Sequence[Rows]) -> bytes:
        lines = []
        for rows in batch:
            fields = [field.name for field in rows.collector.fields]
            for key, sample in rows.samples.items():
                entity = sample.name if rows.collector.exported_as == "name" else key
                path = f"{self.path}{rows.collector.name}.{clean(entity)}"
                for field, value in zip(fields, sample.values, strict=True):
                    if value is not None:
                        lines.append(f"{path}.{field} {value} {rows.ts}\n")
        return "".join(lines).encode()


GRAPHITE = ExporterSpec(name="graphite", config=GraphiteConfig, create=Graphite)
