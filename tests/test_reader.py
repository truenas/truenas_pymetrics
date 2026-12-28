from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import sqlite3
import threading
import time

import pytest

from tests.specs import COLLECTORS, DISK, NEWER_DISK, T0, TEMPERATURE, sample
from truenas_pymetrics.collectors import Field
from truenas_pymetrics.store.reader import QueryTooLargeError, Reader, natural_key
from truenas_pymetrics.store.writer import Run, Writer


def test_a_missing_file_is_the_same_as_no_data(path: Path) -> None:
    with Reader(path) as reader:
        assert reader.entities("disk") == []
        assert reader.query(DISK, ["reads"], T0, T0 + 10, 10).entities == []
        result = reader.query(DISK, ["reads"], T0, T0 + 10, 10, keys=["a"])
    assert result.ts == [T0, T0 + 5, T0 + 10]
    assert [(s.key, s.name, s.fields, s.resets) for s in result.entities] == [("a", None, {"reads": [None] * 3}, [])]
    assert not path.exists()


def test_a_missing_table_is_the_same_as_no_data(path: Path) -> None:
    Writer(path, [TEMPERATURE]).close()
    with Reader(path) as reader:
        assert reader.query(DISK, ["reads", "reads_peak"], T0, T0 + 600, 10).entities == []
    path.unlink()
    sqlite3.connect(path).close()
    path.touch()
    with Reader(path) as reader:
        assert reader.query(DISK, ["reads"], T0, T0 + 600, 10, keys=["a"]).failovers == []


def test_gaps_are_null_and_the_start_moves_back(path: Path, writer: Writer) -> None:
    for ts in (0, 5, 15, 20):
        writer.write(DISK, T0 + ts, {"a": sample(ts, None), "b": sample(100 + ts, ts)})
    writer.commit()
    with Reader(path) as reader:
        result = reader.query(DISK, ["queue", "reads"], T0 + 3, T0 + 24, 100)
        wide = reader.query(DISK, ["reads"], T0, T0 + 20, 3, keys=["b"])
    assert (result.step, result.ts) == (5, [T0, T0 + 5, T0 + 10, T0 + 15, T0 + 20])
    assert [series.fields for series in result.entities] == [
        {"queue": [None] * 5, "reads": [0, 5, None, 15, 20]},
        {"queue": [0, 5, None, 15, 20], "reads": [100, 105, None, 115, 120]},
    ]
    assert (wide.step, wide.entities[0].fields) == (10, {"reads": [100, None, 120]})


def test_a_coarse_table_gives_the_same_values(path: Path, writer: Writer) -> None:
    for ts in range(T0, T0 + 7201, 5):
        # One tick is missing in all tables
        if ts != T0 + 3000:
            writer.write(DISK, ts, {"a": sample(ts - T0, ts % 7)})
    writer.commit()
    with Reader(path) as reader:
        result = reader.query(DISK, ["reads", "queue"], T0, T0 + 7200, 20)
    assert result.step == 600
    assert result.entities[0].fields["reads"] == [None if ts == T0 + 3000 else ts - T0 for ts in result.ts]
    assert result.entities[0].fields["queue"] == [None if ts == T0 + 3000 else ts % 7 for ts in result.ts]


def test_readers_that_start_together_do_not_lock_each_other_out(path: Path) -> None:
    writer = Writer(path, COLLECTORS)
    writer.write(DISK, T0, {"a": sample(1, 1)})
    writer.close()
    errors: list[Exception] = []
    for _ in range(20):
        # Without these files, the first reader needs a lock to make them
        for suffix in ("-wal", "-shm"):
            Path(f"{path}{suffix}").unlink(missing_ok=True)
        barrier = threading.Barrier(8)

        def query() -> None:
            barrier.wait()
            try:
                with Reader(path) as reader:
                    assert reader.query(DISK, ["reads"], T0, T0, 10).entities[0].fields == {"reads": [1]}
            except sqlite3.Error as error:
                errors.append(error)

        threads = [threading.Thread(target=query) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert errors == []


def test_a_row_with_more_columns_than_the_arguments_of_a_function(path: Path) -> None:
    fields = tuple(Field(name=f"f{number}", kind="gauge", unit="", description="") for number in range(250))
    wide = replace(DISK, name="wide", fields=fields, peaks=())
    writer = Writer(path, [wide])
    for ts in (0, 5):
        for key in ("a", "b"):
            writer.write(wide, T0 + ts, {key: sample(*range(ts, ts + 250))})
    writer.close()
    with Reader(path) as reader:
        assert reader.db is not None
        # Newer versions of SQLite allow more than the one of TrueNAS
        reader.db.setlimit(sqlite3.SQLITE_LIMIT_FUNCTION_ARG, 127)
        result = reader.query(wide, [field.name for field in fields], T0, T0 + 5, 10)
    assert [series.key for series in result.entities] == ["a", "b"]
    for series in result.entities:
        assert series.fields == {f"f{number}": [number, number + 5] for number in range(250)}


def test_requested_keys_keep_their_order_and_unknown_ones_are_null(path: Path, writer: Writer) -> None:
    writer.write(DISK, T0, {key: sample(1, 1, name=key) for key in ("sda", "sdb", "sdc")})
    writer.commit()
    with Reader(path) as reader:
        result = reader.query(DISK, ["reads"], T0, T0, 10, keys=["sdc", "gone", "sda", "sdc"])
    assert [(s.key, s.fields["reads"]) for s in result.entities] == [("sdc", [1]), ("gone", [None]), ("sda", [1])]


def test_entities_are_in_natural_order(path: Path, writer: Writer) -> None:
    writer.write(DISK, T0, {key: sample(1, 1) for key in ("cpu10", "cpu", "cpu2", "10", "9", "nvme0n1", "")})
    writer.commit()
    order = ["", "9", "10", "cpu", "cpu2", "cpu10", "nvme0n1"]
    with Reader(path) as reader:
        assert [entity.key for entity in reader.entities("disk")] == order
        assert [series.key for series in reader.query(DISK, ["reads"], T0, T0, 10).entities] == order
    assert sorted(["a10b", "a9c", "a9b"], key=natural_key) == ["a9b", "a9c", "a10b"]


def test_a_peak_covers_the_time_since_the_point_before(path: Path, writer: Writer) -> None:
    for number in range(13):
        writer.write(DISK, T0 + number * 300, {"a": sample(number, 0), "b": sample(0, 0)}, {"a": (100 - number,)})
    writer.commit()
    with Reader(path) as reader:
        fine = reader.query(DISK, ["reads_peak"], T0, T0 + 600, 100, keys=["a"])
        wide = reader.query(DISK, ["reads", "reads_peak"], T0 + 900, T0 + 3600, 4)
    assert (fine.step, fine.entities[0].fields) == (300, {"reads_peak": [100, 99, 98]})
    assert (wide.step, wide.ts) == (900, [T0 + 900, T0 + 1800, T0 + 2700, T0 + 3600])
    # The first point has the rows 1 to 3, and row 0 is at the point before it
    assert wide.entities[0].fields == {"reads": [3, 6, 9, 12], "reads_peak": [99, 96, 93, 90]}
    assert wide.entities[1].fields == {"reads": [0] * 4, "reads_peak": [None] * 4}


def test_a_peak_survives_a_missing_last_row(path: Path, writer: Writer) -> None:
    writer.write(DISK, T0 + 300, {"a": sample(1, 0)}, {"a": (50,)})
    writer.commit()
    with Reader(path) as reader:
        result = reader.query(DISK, ["reads", "reads_peak"], T0, T0 + 600, 2)
    assert result.step == 600
    assert result.entities[0].fields == {"reads": [None, None], "reads_peak": [None, 50]}


def test_peaks_of_a_long_range_come_from_the_hour_table(path: Path, writer: Writer) -> None:
    for number in range(6):
        writer.write(DISK, T0 + number * 3600, {"a": sample(number, 0)}, {"a": (number,)})
    writer.db.execute("DELETE FROM disk_5s")
    writer.db.execute("DELETE FROM disk_5m WHERE ts < ?", (T0 + 5 * 3600,))
    writer.commit()
    with Reader(path) as reader:
        result = reader.query(DISK, ["reads_peak"], T0, T0 + 5 * 3600, 3)
    assert (result.step, result.entities[0].fields) == (7200, {"reads_peak": [0, 2, 4]})


def test_resets_and_failovers_are_after_the_first_point(path: Path, writer: Writer) -> None:
    writer.write(DISK, T0, {"a": sample(1, 1), "b": sample(1, 1)})
    b = writer.entity_id("disk", "b")
    assert b is not None
    for ts in (T0, T0 + 10, T0 + 25):
        writer.add_reset(ts)
    writer.add_reset(T0 + 5, b)
    writer.add_reset(T0 + 10, b)
    for ts, name in ((T0 - 50, ""), (T0 + 1, "A"), (T0 + 2, "A"), (T0 + 7, "B"), (T0 + 15, "A"), (T0 + 90, "B")):
        writer.add_run(Run(ts=ts, boot_id=name, boot_time=T0, controller=name))
    writer.commit()
    with Reader(path) as reader:
        result = reader.query(DISK, ["reads"], T0, T0 + 20, 100)
    assert [series.resets for series in result.entities] == [[T0 + 10], [T0 + 5, T0 + 10]]
    assert result.failovers == [T0 + 7, T0 + 15]


def test_a_query_that_is_too_large(path: Path, writer: Writer) -> None:
    for number in range(13):
        writer.write(DISK, T0 + number * 300, {"a": sample(1, 1), "b": sample(1, 1)}, {"a": (1,)})
    writer.commit()
    with Reader(path) as reader:
        reader.query(DISK, ["reads", "queue"], T0, T0 + 45, 10, max_values=40)
        with pytest.raises(QueryTooLargeError):
            reader.query(DISK, ["reads", "queue"], T0, T0 + 45, 10, max_values=39)
        # A peaks query counts each row that it reads. Here these are 5 points of 3 rows.
        reader.query(DISK, ["reads_peak"], T0, T0 + 3600, 5, keys=["a"], max_values=15)
        with pytest.raises(QueryTooLargeError):
            reader.query(DISK, ["reads_peak"], T0, T0 + 3600, 5, keys=["a"], max_values=14)


def test_unknown_fields_are_an_error(path: Path, writer: Writer) -> None:
    with Reader(path) as reader, pytest.raises(ValueError, match="writes"):
        reader.query(DISK, ["reads", "writes"], T0, T0 + 5, 10)
    with Reader(path) as reader:
        assert reader.query(NEWER_DISK, ["writes"], T0, T0 + 5, 10, keys=["a"]).entities[0].fields == {
            "writes": [None, None]
        }


def test_check_can_stop_a_query_between_two_statements(path: Path, writer: Writer) -> None:
    class ClosedError(Exception):
        pass

    calls = 0

    def check() -> None:
        nonlocal calls
        calls += 1
        if calls == 4:
            raise ClosedError

    with Reader(path, check) as reader:
        with pytest.raises(ClosedError):
            reader.query(DISK, ["reads"], T0, T0 + 5, 10)
        assert reader.db is not None and not reader.db.in_transaction


def test_interrupt_stops_a_statement_and_is_harmless_after_close(path: Path, writer: Writer) -> None:
    reader = Reader(path)
    timer = threading.Timer(0.1, reader.interrupt)
    timer.start()
    begin = time.monotonic()
    with pytest.raises(sqlite3.OperationalError, match="interrupted"):
        reader.select("WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT COUNT(*) FROM n")
    assert time.monotonic() - begin < 5
    timer.join()
    reader.close()
    reader.interrupt()


def test_queries_use_the_primary_key(path: Path, writer: Writer, monkeypatch: pytest.MonkeyPatch) -> None:
    writer.write(DISK, T0, {"a": sample(1, 1)}, {"a": (1,)})
    writer.commit()
    with Reader(path) as reader:
        plans: list[str] = []
        select = reader.select

        def explain(sql: str, args: object = ()) -> list[tuple[object, ...]]:
            if "CROSS JOIN" in sql:
                plans.append(" / ".join(str(row[3]) for row in select("EXPLAIN QUERY PLAN " + sql, args)))  # type: ignore[arg-type]
            return select(sql, args)  # type: ignore[arg-type]

        monkeypatch.setattr(reader, "select", explain)
        for keys in (["a"], None):
            reader.query(DISK, ["reads"], T0, T0 + 3600, 100, keys=keys)
            reader.query(DISK, ["reads", "reads_peak"], T0, T0 + 3600, 100, keys=keys)
    assert len(plans) == 4
    assert all("SEARCH s USING PRIMARY KEY (ts=? AND entity_id=?)" in plan for plan in plans[:2]), plans
    assert all("SEARCH s USING PRIMARY KEY (ts=?)" in plan for plan in plans[2:]), plans
    assert not any("SCAN s" in plan for plan in plans)


def test_a_busy_thread_does_not_slow_down_each_row(path: Path, writer: Writer) -> None:
    for tick in range(1000):
        writer.write(DISK, T0 + tick * 5, {"a": sample(tick, 1)})
    writer.commit()
    stop = threading.Event()

    def work() -> None:
        while not stop.is_set():
            pass

    thread = threading.Thread(target=work)
    thread.start()
    try:
        begin = time.monotonic()
        with Reader(path) as reader:
            result = reader.query(DISK, ["reads"], T0, T0 + 4995, 1000)
        took = time.monotonic() - begin
    finally:
        stop.set()
        thread.join()
    assert result.entities[0].fields["reads"] == list(range(1000))
    # One wait of 5 ms for each row would take 5 seconds
    assert took < 2


def test_the_writer_is_not_blocked_by_a_reader(path: Path) -> None:
    writer = Writer(path, COLLECTORS)
    writer.write(DISK, T0, {"a": sample(1, 1)})
    writer.commit()
    with Reader(path) as reader:
        reader.select("BEGIN")
        assert reader.select("SELECT COUNT(*) FROM disk_5s") == [(1,)]
        writer.write(DISK, T0 + 5, {"a": sample(1, 1)})
        writer.commit()
        writer.checkpoint()
        assert reader.select("SELECT COUNT(*) FROM disk_5s") == [(1,)]
    writer.close()
