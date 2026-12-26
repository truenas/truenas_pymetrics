from __future__ import annotations

import logging
from pathlib import Path

import pytest

from tests.specs import ARC, COLLECTORS, DISK, T0, TEMPERATURE, sample
from truenas_pymetrics.store.reader import Entity, Reader
from truenas_pymetrics.store.writer import Run, Writer


def times(writer: Writer, table: str) -> list[int]:
    return [row[0] for row in writer.db.execute(f"SELECT ts FROM {table} ORDER BY ts")]


def test_a_tick_goes_to_each_table_that_is_due(writer: Writer) -> None:
    for ts in (T0, T0 + 5, T0 + 300, T0 + 3600):
        writer.write(DISK, ts, {"a": sample(1, 2)})
    assert times(writer, "disk_5s") == [T0, T0 + 5, T0 + 300, T0 + 3600]
    assert times(writer, "disk_5m") == [T0, T0 + 300, T0 + 3600]
    assert times(writer, "disk_1h") == [T0, T0 + 3600]
    writer.write(TEMPERATURE, T0 + 300, {"a": sample(30)})
    assert times(writer, "disktemp_5m") == [T0 + 300]
    assert times(writer, "disktemp_1h") == []
    with pytest.raises(ValueError):
        writer.write(ARC, T0 + 5, {"arc": sample(1)})


def test_the_same_tick_two_times_gives_one_row(writer: Writer) -> None:
    writer.write(DISK, T0, {"a": sample(1, 2)})
    writer.write(DISK, T0, {"a": sample(3, 4)})
    assert writer.db.execute("SELECT reads, queue FROM disk_5s").fetchall() == [(3, 4)]


def test_an_entity_keeps_its_id_when_its_name_changes(path: Path) -> None:
    writer = Writer(path, COLLECTORS)
    writer.write(DISK, T0, {"zil": sample(1, 1, name="sda"), "data": sample(2, 2, name="sdc")})
    before = {key: writer.entity_id("disk", key) for key in ("zil", "data")}
    writer.close()
    writer = Writer(path, COLLECTORS)
    writer.write(DISK, T0 + 5, {"zil": sample(5, 1, name="sdc"), "data": sample(6, 2, name="sda")})
    assert {key: writer.entity_id("disk", key) for key in ("zil", "data")} == before
    assert writer.entity_id("disk", "other") is None
    writer.close()
    with Reader(path) as reader:
        assert reader.entities("disk") == [Entity(key="data", name="sda"), Entity(key="zil", name="sdc")]
        result = reader.query(DISK, ["reads"], T0, T0 + 5, 10, keys=["zil"])
    assert (result.entities[0].name, result.entities[0].fields) == ("sdc", {"reads": [1, 5]})


def test_the_same_key_in_two_collectors_is_two_entities(writer: Writer) -> None:
    writer.write(DISK, T0, {"a": sample(1, 1)})
    writer.write(TEMPERATURE, T0, {"a": sample(1)})
    assert writer.entity_id("disk", "a") != writer.entity_id("disktemp", "a")


def test_a_value_above_64_bits_is_null_and_logged_one_time(writer: Writer, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR):
        for ts in (T0, T0 + 5):
            writer.write(
                DISK, ts, {"a": sample(2**64 - 4096, 7), "b": sample(2**63 - 1, None), "c": sample(-(2**63), 0)}
            )
    rows = writer.db.execute("SELECT reads, queue FROM disk_5s WHERE ts = ? ORDER BY entity_id", (T0,)).fetchall()
    assert rows == [(None, 7), (2**63 - 1, None), (-(2**63), 0)]
    assert [record.getMessage() for record in caplog.records] == [f"disk.reads of a is out of range: {2**64 - 4096}"]


def test_the_peak_of_an_hour_is_the_highest_of_its_twelve_rows(writer: Writer) -> None:
    peaks = [900, 1, 2, 3, 50, 4, 5, 6, 7, 8, 9, 10, 11]
    for number, peak in enumerate(peaks):
        rows = {"a": sample(number, 0), "b": sample(number, 0)}
        writer.write(DISK, T0 + number * 300, rows, {"a": (peak,)})
    # The first row belongs to the hour before
    query = "SELECT reads_peak FROM disk_1h WHERE ts = ? ORDER BY entity_id"
    assert writer.db.execute(query, (T0 + 3600,)).fetchall() == [(50,), (None,)]
    assert writer.db.execute(query, (T0,)).fetchall() == [(900,), (None,)]


def test_a_reader_sees_only_committed_rows(path: Path, writer: Writer) -> None:
    def reads() -> list[int | None]:
        with Reader(path) as reader:
            result = reader.query(DISK, ["reads"], T0, T0, 10, keys=["a"])
        return result.entities[0].fields["reads"]

    writer.write(DISK, T0, {"a": sample(1, 2)})
    assert reads() == [None]
    writer.commit()
    assert reads() == [1]


def test_close_commits_and_leaves_one_file(path: Path) -> None:
    writer = Writer(path, COLLECTORS)
    writer.write(DISK, T0, {"a": sample(1, 2)})
    writer.close()
    assert [file.name for file in path.parent.iterdir()] == ["metrics.db"]
    with Reader(path) as reader:
        assert reader.query(DISK, ["reads"], T0, T0, 10).entities[0].fields == {"reads": [1]}
    # A reader makes the two other files again when there is no writer, and the next writer uses and removes them
    Writer(path, COLLECTORS).close()
    assert [file.name for file in path.parent.iterdir()] == ["metrics.db"]


def test_abandon_drops_the_rows_and_the_entities_since_the_last_commit(path: Path) -> None:
    writer = Writer(path, COLLECTORS)
    writer.write(DISK, T0, {"a": sample(1, 2)})
    writer.commit()
    writer.write(DISK, T0 + 5, {"a": sample(1, 2), "b": sample(3, 4)})
    writer.abandon()
    writer = Writer(path, COLLECTORS)
    assert times(writer, "disk_5s") == [T0]
    assert writer.entity_id("disk", "b") is None
    writer.abandon()


def test_the_last_run_is_the_newest_row_and_not_the_highest_time(writer: Writer) -> None:
    assert writer.last_run() is None
    writer.add_run(Run(ts=T0, boot_id="one", boot_time=T0, controller="A"))
    writer.add_run(Run(ts=T0 - 9000, boot_id="two", boot_time=T0, controller="B"))
    assert writer.last_run() == Run(ts=T0 - 9000, boot_id="two", boot_time=T0, controller="B")


def test_resets_can_be_written_two_times_and_removed(writer: Writer) -> None:
    writer.add_reset(T0)
    writer.add_reset(T0)
    writer.add_reset(T0, 7)
    writer.remove_reset(T0)
    assert writer.db.execute("SELECT ts, entity_id FROM resets").fetchall() == [(T0, 7)]


def test_rows_from_before_a_clock_step_are_replaced(path: Path) -> None:
    writer = Writer(path, COLLECTORS)
    for ts in range(T0, T0 + 601, 5):
        writer.write(DISK, ts, {"a": sample(ts - T0, 0), "gone": sample(1, 1)})
    # The clock steps back to T0 + 300. The tick at T0 + 305 is skipped.
    for ts in (T0 + 300, T0 + 305, T0 + 310):
        writer.delete_tick(ts)
        if ts != T0 + 305:
            writer.write(DISK, ts, {"a": sample(ts, 0)})
    writer.close()
    with Reader(path) as reader:
        result = reader.query(DISK, ["reads"], T0 + 295, T0 + 315, 10)
        coarse = reader.query(DISK, ["reads", "reads_peak"], T0 + 300, T0 + 600, 10)
    fields = {series.key: series.fields["reads"] for series in result.entities}
    assert fields == {"a": [295, T0 + 300, None, T0 + 310, 315], "gone": [1, None, None, None, 1]}
    assert {series.key: series.fields["reads"] for series in coarse.entities} == {
        "a": [T0 + 300, 600],
        "gone": [None, 1],
    }
