from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import json
from pathlib import Path

__all__ = ("CONFIG_PATH", "DATABASE_PATH", "Config", "ConfigError", "dump_config", "load_config")

CONFIG_PATH = Path("/etc/truenas_metrics.json")
DATABASE_PATH = Path("/var/db/system/metrics/metrics.db")


class ConfigError(Exception):
    """The configuration file is missing or not valid."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Config:
    """The settings of the daemon. The controller is empty on a system without HA."""

    controller: str = ""
    ignore_interfaces: tuple[str, ...] = ()
    keep_fine_days: int = 7
    keep_5m_days: int = 30
    keep_1h_days: int = 1825


def dump_config(config: Config) -> str:
    """Return the content of the configuration file."""
    return json.dumps(asdict(config), indent=4) + "\n"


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
    if not isinstance(data["controller"], str):
        raise ConfigError("controller must be a text")
    if not isinstance(interfaces, list) or not all(isinstance(name, str) for name in interfaces):
        raise ConfigError("ignore_interfaces must be a list of names")
    for name in ("keep_fine_days", "keep_5m_days", "keep_1h_days"):
        if type(data[name]) is not int or data[name] < 1:
            raise ConfigError(f"{name} must be a number of days")
    return Config(**{**data, "ignore_interfaces": tuple(interfaces)})
