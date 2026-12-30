from __future__ import annotations

import socket
import time

from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Options, Sample

__all__ = ("FIELDS", "LIMIT", "UPS", "VARIABLES", "UPSCollector", "parse", "read_answer", "to_int")

FIELDS = (
    Field(name="battery_charge", kind="gauge", unit="1/1000 %", description="Charge of the battery"),
    Field(name="battery_runtime", kind="gauge", unit="s", description="Time that the battery lasts with this load"),
    Field(name="battery_voltage", kind="gauge", unit="1/1000 V", description="Voltage of the battery"),
    Field(name="input_voltage", kind="gauge", unit="1/1000 V", description="Voltage of the input"),
    Field(name="input_current", kind="gauge", unit="1/1000 A", description="Current of the input"),
    Field(name="input_frequency", kind="gauge", unit="1/1000 Hz", description="Frequency of the input"),
    Field(name="output_voltage", kind="gauge", unit="1/1000 V", description="Voltage of the output"),
    Field(name="load", kind="gauge", unit="1/1000 %", description="Load in percent of the highest one"),
    Field(name="temperature", kind="gauge", unit="1/1000 °C", description="Temperature of the UPS"),
)

# The variable of the NUT server for each field, and the factor of its value
VARIABLES = (
    ("battery.charge", 1000),
    ("battery.runtime", 1),
    ("battery.voltage", 1000),
    ("input.voltage", 1000),
    ("input.current", 1000),
    ("input.frequency", 1000),
    ("output.voltage", 1000),
    ("ups.load", 1000),
    ("ups.temperature", 1000),
)

# How many seconds the server has for its answer. This is less than a tick waits for the thread.
LIMIT = 0.8


def read_answer(host: str, port: int, identifier: str) -> str:
    """Return the answer of a NUT server to the question for all variables of a UPS."""
    end = time.monotonic() + LIMIT
    last_line = f"END LIST VAR {identifier}\n".encode()
    answer = b""
    with socket.create_connection((host, port), LIMIT) as connection:
        connection.sendall(f"LIST VAR {identifier}\n".encode())
        while not answer.startswith(b"ERR ") and not answer.endswith(last_line):
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError("timed out")
            connection.settimeout(left)
            part = connection.recv(65536)
            if not part:
                raise ConnectionError("The NUT server closed the connection")
            answer += part
    return answer.decode(errors="replace")


def parse(answer: str) -> dict[str, str]:
    """Return the variables of an answer. An answer that is an error has none."""
    variables = {}
    for line in answer.splitlines():
        if line.startswith("VAR "):
            _, _, name, value = line.split(" ", 3)
            variables[name] = value.strip('"')
    return variables


def to_int(text: str | None, factor: int) -> int | None:
    """Return a value as an integer, or None when the UPS gives no useful number."""
    try:
        value = float(text or "")
    except ValueError:
        return None
    # A driver can give any text, and the database has no place for a larger number
    return round(value * factor) if abs(value) < 1e9 else None


class UPSCollector:
    """Reads the UPS from the NUT server, which can run on another system."""

    def __init__(self, options: Options) -> None:
        self.host = options.ups_host
        self.port = options.ups_port
        self.identifier = options.ups_identifier

    def open(self) -> None: ...

    def close(self) -> None: ...

    def read(self) -> dict[str, Sample]:
        if not self.host:
            return {}
        try:
            variables = parse(read_answer(self.host, self.port, self.identifier))
        except OSError:
            # The service of the UPS can be stopped, and middleware has alerts for a UPS that is lost
            return {}
        if not variables:
            return {}
        values = tuple(to_int(variables.get(name), factor) for name, factor in VARIABLES)
        return {"ups": Sample(name=self.identifier, values=values)}


UPS = CollectorSpec(name="ups", interval=60, fields=FIELDS, create=UPSCollector, runs_in="thread")
