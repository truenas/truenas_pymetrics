from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import json
from pathlib import Path
from typing import get_type_hints

from truenas_pymetrics.collectors import COLLECTORS
from truenas_pymetrics.exporters import EXPORTERS
from truenas_pymetrics.exporters.spec import INTERVALS, ExporterConfig

__all__ = ("CONFIG_PATH", "DATABASE_PATH", "Config", "ConfigError", "dump_config", "load_config", "load_exporter")

CONFIG_PATH = Path("/etc/truenas_metrics.json")
DATABASE_PATH = Path("/var/db/system/metrics/metrics.db")


class ConfigError(Exception):
    """The configuration file is missing or not valid."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Config:
    """The settings of the daemon.

    The controller is empty on a system without HA, and ups_host is empty on a system without a UPS."""

    controller: str = ""
    ignore_interfaces: tuple[str, ...] = ()
    keep_fine_days: int = 7
    keep_5m_days: int = 30
    keep_1h_days: int = 1825
    ups_host: str = ""
    ups_port: int = 3493
    ups_identifier: str = "ups"
    exporters: tuple[ExporterConfig, ...] = ()


def dump_config(config: Config) -> str:
    """Return the content of the configuration file."""
    types = {spec.config: spec.name for spec in EXPORTERS}
    exporters = [{"type": types[type(exporter)], **asdict(exporter)} for exporter in config.exporters]
    return json.dumps({**asdict(config), "exporters": exporters}, indent=4) + "\n"


def load_config(path: Path = CONFIG_PATH) -> Config:
    """Read the configuration file.

    Each setting must be there. A default value for a missing limit could be lower than the one of the user, and
    history would then be deleted."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise ConfigError(f"Cannot read {path}: {error}") from error
    names = {field.name for field in fields(Config)}
    if not isinstance(data, dict) or data.keys() != names:
        raise ConfigError(f"{path} must have exactly these settings: {', '.join(sorted(names))}")
    interfaces = data["ignore_interfaces"]
    for name in ("controller", "ups_host", "ups_identifier"):
        if not isinstance(data[name], str):
            raise ConfigError(f"{name} must be a text")
    if not isinstance(interfaces, list) or not all(isinstance(name, str) for name in interfaces):
        raise ConfigError("ignore_interfaces must be a list of names")
    for name in ("keep_fine_days", "keep_5m_days", "keep_1h_days"):
        if type(data[name]) is not int or data[name] < 1:
            raise ConfigError(f"{name} must be a number of days")
    if type(data["ups_port"]) is not int:
        raise ConfigError("ups_port must be a number")
    if not isinstance(data["exporters"], list):
        raise ConfigError("exporters must be a list")
    exporters = tuple(load_exporter(exporter) for exporter in data["exporters"])
    return Config(**{**data, "ignore_interfaces": tuple(interfaces), "exporters": exporters})


def load_exporter(data: object) -> ExporterConfig:
    """Return the settings of an exporter from its part of the configuration file."""
    if not isinstance(data, dict):
        raise ConfigError("An exporter must have settings")
    spec = next((spec for spec in EXPORTERS if spec.name == data.get("type")), None)
    if spec is None:
        raise ConfigError(f"There is no exporter of the type {data.get('type')}")
    settings = {name: value for name, value in data.items() if name != "type"}
    types = get_type_hints(spec.config)
    if settings.keys() != types.keys():
        raise ConfigError(f"The exporter must have exactly these settings: type, {', '.join(sorted(types))}")
    collectors = settings.pop("collectors")
    for name, value in settings.items():
        if type(value) is not types[name]:
            raise ConfigError(f"{name} of an exporter must be of the type {types[name].__name__}")
    if settings["interval"] not in INTERVALS:
        raise ConfigError(f"interval of an exporter must be one of {', '.join(map(str, INTERVALS))}")
    known = tuple(spec.name for spec in COLLECTORS)
    if not isinstance(collectors, list) or not all(name in known for name in collectors):
        raise ConfigError("collectors of an exporter must be a list of collectors")
    return spec.config(**settings, collectors=tuple(collectors))
