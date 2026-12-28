from __future__ import annotations

from dataclasses import replace
import faulthandler
from pathlib import Path
import sqlite3
import threading
import time

import pytest

from tests.machine import SPEED, Machine
from tests.specs import T0
from truenas_pymetrics import daemon as module
from truenas_pymetrics.config import Config, dump_config, load_config
from truenas_pymetrics.sources import ThreadSource
from truenas_pymetrics.store.reader import Reader
from truenas_pymetrics.store.writer import Writer


@pytest.fixture
def machine(path: Path) -> Machine:
    return Machine(path, T0 - 1)


def values(machine: Machine, field: str = "total", key: str = "a", collector: int = 0) -> dict[int, int]:
    """Return the stored values of one entity by their time."""
    spec = machine.specs[collector]
    suffix = {5: "5s", 60: "1m", 300: "5m"}[spec.interval]
    db = sqlite3.connect(machine.path)
    rows = db.execute(
        f"SELECT ts, {field} FROM {spec.name}_{suffix} JOIN entities USING (entity_id) WHERE key = ? ORDER BY ts",
        (key,),
    ).fetchall()
    db.close()
    return dict(rows)


def fill_pool(machine: Machine) -> None:
    """Let SQLite fail as on a full pool. The next connection works again."""
    assert machine.daemon.recorder is not None
    db = machine.daemon.recorder.writer.db
    db.execute(f"PRAGMA max_page_count = {db.execute('PRAGMA page_count').fetchone()[0]}")


def test_each_collector_has_its_interval(machine: Machine) -> None:
    machine.run(601)
    machine.daemon.stop()
    assert list(values(machine)) == list(range(T0, T0 + 601, 5))
    assert list(values(machine, collector=1)) == list(range(T0, T0 + 601, 60))
    assert list(values(machine, collector=2)) == [T0, T0 + 300, T0 + 600]


def test_a_skipped_tick_when_all_collectors_are_due(machine: Machine, caplog: pytest.LogCaptureFixture) -> None:
    machine.run(296)
    machine.sleep(7)
    machine.run(700)
    machine.daemon.stop()
    assert T0 + 300 not in values(machine)
    assert T0 + 300 not in values(machine, collector=2)
    assert machine.daemon.skipped == 1
    assert "Skipped 1 ticks" in caplog.text
    machine.check_rates()


def test_rows_are_committed_each_minute_and_at_a_stop(machine: Machine) -> None:
    machine.run(86)
    assert max(values(machine)) == T0 + 60
    machine.daemon.stop()
    assert max(values(machine)) == T0 + 85
    assert [file.name for file in machine.path.parent.iterdir()] == ["metrics.db"]


def test_a_kill_loses_only_the_rows_since_the_last_commit(machine: Machine) -> None:
    machine.run(86)
    machine.restart(kill=True)
    machine.run(60)
    machine.daemon.stop()
    assert [ts - T0 for ts in values(machine)][11:15] == [55, 60, 90, 95]
    machine.check_rates()


def test_peaks_are_the_highest_rate_of_5_minutes(machine: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "monotonic", lambda: machine.uptime)
    machine.run(100)
    machine.offset += 10_000
    machine.run(520)
    machine.daemon.stop()
    with Reader(machine.path) as reader:
        result = reader.query(machine.specs[0], ["peak"], T0, T0 + 600, 10, keys=["a"])
    assert result.entities[0].fields["peak"] == [None, SPEED + 2000, SPEED]


def test_a_short_total_starts_again_while_the_daemon_runs_and_while_it_is_stopped(machine: Machine) -> None:
    machine.offset = 2**32 - round(machine.uptime * SPEED) - 5000
    machine.run(120)
    machine.offset += 2**32 - 15000
    machine.run(3)
    machine.restart(off=100)
    machine.run(120)
    machine.daemon.stop()
    stored = list(values(machine, "short").values())
    assert stored == sorted(stored)
    assert stored[-1] > 2**32
    assert (stored[-1] - list(values(machine).values())[-1]) % 2**32 == 0


def test_a_total_that_goes_down_is_a_reset_of_this_entity(machine: Machine) -> None:
    machine.run(61)
    machine.offset -= 50_000
    machine.run(60)
    machine.daemon.stop()
    with Reader(machine.path) as reader:
        assert reader.query(machine.specs[0], ["total"], T0, T0 + 120, 100).entities[0].resets == [T0 + 65]
    machine.check_rates()


def test_an_entity_that_comes_back_is_a_reset_only_for_itself(machine: Machine) -> None:
    machine.run(61)
    machine.entities.remove("b")
    machine.run(60)
    machine.entities.append("b")
    machine.run(60)
    machine.daemon.stop()
    with Reader(machine.path) as reader:
        resets = [series.resets for series in reader.query(machine.specs[0], ["total"], T0, T0 + 180, 100).entities]
    assert resets == [[], [T0 + 125]]


def test_a_full_pool_loses_rows_and_no_history(machine: Machine, caplog: pytest.LogCaptureFixture) -> None:
    machine.run(301)
    fill_pool(machine)
    # A disk that appears while the pool is full must not get the number of another one
    machine.entities.insert(0, "new")
    machine.entities += [f"more {number}" for number in range(2000)]
    machine.run(3)
    assert machine.daemon.recorder is None
    assert machine.daemon.error is not None
    del machine.entities[3:]
    machine.run(300)
    assert machine.daemon.error is None
    machine.daemon.stop()
    assert [record.getMessage() for record in caplog.records] == [
        "Cannot write to the database: database or disk is full"
    ]
    assert min(values(machine)) == T0
    assert values(machine, key="new")
    db = sqlite3.connect(machine.path)
    assert db.execute("SELECT COUNT(DISTINCT entity_id) FROM fast_5s").fetchone()[0] == 3
    db.close()
    assert machine.check_rates() > 200


def test_retention_that_fails_loses_no_new_row(machine: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    machine.run(299)
    assert machine.daemon.recorder is not None
    recorder = machine.daemon.recorder

    def fail() -> None:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(recorder.writer, "checkpoint", fail)
    machine.run(3)
    assert machine.daemon.recorder is recorder
    assert max(values(machine)) == T0 + 300


def test_a_damaged_database_starts_again_while_a_reader_has_it_open(machine: Machine) -> None:
    machine.run(601)
    machine.daemon.stop()
    reader = Reader(machine.path)
    reader.select("SELECT COUNT(*) FROM runs")
    data = bytearray(machine.path.read_bytes())
    data[16384:] = b"\xff" * (len(data) - 16384)
    machine.path.write_bytes(data)
    machine.daemon = machine.start()
    machine.run(200)
    machine.daemon.stop()
    reader.close()
    assert min(values(machine)) > T0 + 600
    assert machine.check_rates() > 50


def test_a_collector_that_fails_is_opened_again(machine: Machine, caplog: pytest.LogCaptureFixture) -> None:
    opened = []
    source = machine.daemon.sources[0]
    source.collector.open = lambda: opened.append(machine.wall)  # type: ignore[method-assign]

    def fail() -> None:
        raise OSError("broken")

    machine.run(20)
    machine.hooks["fast"] = fail
    machine.run(60)
    del machine.hooks["fast"]
    machine.run(20)
    machine.daemon.stop()
    # One time at the start, and again for each tick after a failure
    assert len(opened) == 13
    assert [record.getMessage() for record in caplog.records] == ["The collector fast failed: OSError: broken"]
    assert len(values(machine, collector=1)) == 2
    machine.check_rates()


def test_a_collector_that_hangs_in_its_thread(machine: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "THREAD_WAIT", 0.05)
    fast = machine.specs[0]
    network = replace(fast, name="net", create=machine.creator("net"), runs_in="thread")
    machine.specs = (fast, network)
    machine.daemon = machine.start()
    release = threading.Event()
    machine.run(20)
    machine.hooks["net"] = lambda: release.wait(10)
    begin = time.monotonic()
    machine.run(100)
    # Only the first tick waits
    assert time.monotonic() - begin < 1
    del machine.hooks["net"]
    release.set()
    time.sleep(0.05)
    machine.run(20)
    machine.hooks["net"] = lambda: time.sleep(10)
    machine.run(5)
    begin = time.monotonic()
    machine.daemon.stop()
    assert time.monotonic() - begin < 1
    times = list(values(machine))
    assert times == list(range(T0, times[-1] + 1, 5))
    machine.check_rates()
    # The rows of the time without an answer are missing, and the late answer was thrown away
    missing = sorted(set(times) - set(values(machine, collector=1)))
    assert missing[:20] == list(range(T0 + 25, T0 + 125, 5))
    assert len(missing) == 21


@pytest.fixture
def early(machine: Machine, monkeypatch: pytest.MonkeyPatch) -> Machine:
    """A machine whose slow collector reads early. An answer arrives before the next tick, unless "hangs" is set."""
    machine.specs = (*machine.specs[:2], replace(machine.specs[2], runs_in="early"))
    machine.daemon = machine.start()
    ask = ThreadSource.ask

    def ask_and_wait(source: ThreadSource) -> bool:
        asked = ask(source)
        while asked and "hangs" not in machine.hooks and source.answers.empty():
            time.sleep(0.0001)
        return asked

    monkeypatch.setattr(ThreadSource, "ask", ask_and_wait)
    return machine


def test_an_early_read_starts_1_minute_before_its_row(early: Machine) -> None:
    reads: list[int] = []
    early.hooks["slow"] = lambda: reads.append(round(early.wall) - T0)
    early.run(521)
    # The next read starts one tick later, because its tick is skipped
    early.sleep(23)
    early.run(700)
    early.daemon.stop()
    # The daemon starts with a tick where a row is due, and this read has not started then
    assert reads == [240, 545, 840, 1140]
    fast, slow = values(early), values(early, collector=2)
    assert list(slow) == [T0 + 300, T0 + 600, T0 + 900, T0 + 1200]
    assert slow[T0 + 300] == fast[T0 + 240]
    assert slow[T0 + 600] == fast[T0 + 545]


def test_a_start_shortly_before_an_early_row(early: Machine, caplog: pytest.LogCaptureFixture) -> None:
    early.sleep(270)
    early.run(35)
    early.daemon.stop()
    assert list(values(early, collector=2)) == [T0 + 300]
    assert not caplog.records


def test_an_early_read_that_hangs(early: Machine, caplog: pytest.LogCaptureFixture) -> None:
    release = threading.Event()
    early.run(230)
    early.hooks |= {"hangs": lambda: None, "slow": lambda: release.wait(10)}
    begin = time.monotonic()
    early.run(600)
    assert time.monotonic() - begin < 2
    del early.hooks["slow"]
    release.set()
    while early.daemon.early[0].answers.empty():
        time.sleep(0.001)
    del early.hooks["hangs"]
    early.run(300)
    early.hooks |= {"hangs": lambda: None, "slow": lambda: time.sleep(10)}
    early.run(300)
    begin = time.monotonic()
    early.daemon.stop()
    assert time.monotonic() - begin < 1
    assert list(values(early)) == list(range(T0, max(values(early)) + 1, 5))
    slow = values(early, collector=2)
    # The late answer is thrown away
    assert list(slow) == [T0 + 900]
    assert slow[T0 + 900] > values(early)[T0 + 800]
    assert [record.getMessage() for record in caplog.records] == ["The collector slow does not answer"]


def test_an_early_read_that_fails(early: Machine, caplog: pytest.LogCaptureFixture) -> None:
    def fail() -> None:
        raise OSError("broken")

    early.hooks["slow"] = fail
    early.run(310)
    del early.hooks["slow"]
    early.run(300)
    early.daemon.stop()
    assert list(values(early, collector=2)) == [T0 + 600]
    assert [record.getMessage() for record in caplog.records] == ["The collector slow failed: OSError: broken"]


def test_an_early_read_is_not_the_slowest_collector(early: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    lines: list[str] = []
    monkeypatch.setattr(module, "notify", lines.append)
    early.hooks["slow"] = lambda: time.sleep(0.05)
    early.run(310)
    assert len(lines) == 6
    assert not [line for line in lines if "slowest collector slow" in line]


def test_the_status_line(machine: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    lines: list[str] = []
    monkeypatch.setattr(module, "notify", lines.append)
    machine.run(110)
    assert len(lines) == 2
    assert lines[1].startswith("STATUS=Last tick at ")
    assert "0 ticks skipped, slowest collector " in lines[1] and lines[1].endswith(" MB")

    def fail() -> None:
        raise sqlite3.OperationalError("disk I/O error")

    machine.daemon.stop()
    monkeypatch.setattr(machine.daemon, "open", fail)
    machine.run(62)
    assert lines[-1].endswith("database error: disk I/O error")


def test_a_tick_that_hangs_writes_the_stacks_one_time(
    machine: Machine, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(module, "HANG_SECONDS", 0.05)
    dump = faulthandler.dump_traceback_later
    # pytest replaces stderr, and faulthandler needs the real file
    monkeypatch.setattr("faulthandler.dump_traceback_later", lambda seconds: dump(seconds, file=2))

    def hang() -> None:
        time.sleep(0.3)
        machine.hooks["fast"] = machine.stop_event.set

    machine.hooks["fast"] = hang
    machine.daemon.run()
    assert capfd.readouterr().err.count("Timeout (") == 1


def test_a_start_fails_without_a_configuration_or_a_mount(
    path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    config = path.parent / "config.json"
    monkeypatch.setattr(module, "DATABASE_PATH", path)
    monkeypatch.setattr(module, "load_config", lambda: load_config(config))
    assert module.main() == 1
    assert "Cannot read" in caplog.text
    config.write_text(dump_config(Config()))
    assert module.main() == 1
    assert "is not mounted" in caplog.text
    assert not path.exists()


def test_the_daemon_is_ready_before_it_opens_the_database(machine: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    monkeypatch.setattr(module, "load_config", Config)
    monkeypatch.setattr("os.path.ismount", lambda path: True)
    monkeypatch.setattr(module, "BOOT_ID", machine.path.parent / "boot_id")
    (machine.path.parent / "boot_id").write_text("boot\n")
    monkeypatch.setattr("signal.signal", lambda *args: None)
    monkeypatch.setattr(module, "notify", lambda message: events.append(message))
    monkeypatch.setattr(module.Daemon, "run", lambda self: events.append("run"))
    monkeypatch.setattr(Writer, "__init__", lambda *args: events.append("open"))
    assert module.main() == 0
    assert events == ["READY=1", "run"]
