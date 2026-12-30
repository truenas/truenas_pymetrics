from __future__ import annotations

import json
from pathlib import Path
import socket
from typing import Any

import pytest

from truenas_pymetrics.config import Config, ConfigError, dump_config, load_config
from truenas_pymetrics.exporters import GraphiteConfig
from truenas_pymetrics.notify import notify

GRAPHITE = GraphiteConfig(
    name="lab", interval=10, collectors=("disk", "net"), host="192.0.2.1", port=2003, prefix="", namespace="nas1"
)


def test_the_file_has_all_settings(tmp_path: Path) -> None:
    config = Config(
        controller="B",
        ignore_interfaces=("ntb0", "eno1"),
        keep_fine_days=3,
        keep_5m_days=40,
        keep_1h_days=500,
        ups_host="192.0.2.2",
        ups_port=3494,
        ups_identifier="rack.1",
        exporters=(GRAPHITE, GraphiteConfig(name="other", host="graphite", port=1, prefix="a.b", namespace="c")),
    )
    path = tmp_path / "config.json"
    path.write_text(dump_config(config))
    assert load_config(path) == config


@pytest.mark.parametrize(
    "change",
    [
        {"keep_fine_days": 0},
        {"keep_fine_days": "7"},
        {"keep_5m_days": True},
        {"keep_1h_days": None},
        {"controller": None},
        {"ignore_interfaces": "ntb0"},
        {"ignore_interfaces": [1]},
        {"ups_host": None},
        {"ups_port": "3493"},
        {"ups_port": True},
        {"ups_identifier": 1},
        {"other": 1},
        {"exporters": None},
        {"exporters": [1]},
        {"exporters": [{}]},
    ],
)
def test_a_wrong_setting_is_an_error(tmp_path: Path, change: dict[str, Any]) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps(json.loads(dump_config(Config())) | change))
    with pytest.raises(ConfigError):
        load_config(path)


@pytest.mark.parametrize(
    "change",
    [
        {"type": "other"},
        {"type": None},
        {"name": 1},
        {"port": "2003"},
        {"port": True},
        {"interval": 35},
        {"interval": 0},
        {"collectors": "disk"},
        {"collectors": ["unknown"]},
        {"collectors": [{}]},
        {"other": 1},
    ],
)
def test_a_wrong_setting_of_an_exporter_is_an_error(tmp_path: Path, change: dict[str, Any]) -> None:
    path = tmp_path / "config.json"
    data = json.loads(dump_config(Config(exporters=(GRAPHITE,))))
    data["exporters"][0] |= change
    path.write_text(json.dumps(data))
    with pytest.raises(ConfigError):
        load_config(path)


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"controller": "A"}', "not json"])
def test_a_missing_setting_never_gets_a_default_value(tmp_path: Path, text: str) -> None:
    path = tmp_path / "config.json"
    with pytest.raises(ConfigError):
        load_config(path)
    path.write_text(text)
    with pytest.raises(ConfigError):
        load_config(path)


def test_notify(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    notify("READY=1")
    # The path of a socket must be short
    monkeypatch.chdir("/tmp")
    path = Path(f"/tmp/pymetrics-{id(caplog)}.sock")
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as server:
        server.bind(str(path))
        monkeypatch.setenv("NOTIFY_SOCKET", str(path))
        notify("READY=1")
        assert server.recv(100) == b"READY=1"
    path.unlink()
    assert not caplog.records
    notify("READY=1")
    assert len(caplog.records) == 1
