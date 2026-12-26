from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.specs import COLLECTORS
from truenas_pymetrics.store.writer import Writer


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "metrics.db"


@pytest.fixture
def writer(path: Path) -> Iterator[Writer]:
    writer = Writer(path, COLLECTORS)
    yield writer
    writer.abandon()
