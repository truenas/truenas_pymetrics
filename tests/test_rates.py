from __future__ import annotations

from truenas_pymetrics.rates import busy_share, busy_shares, field_rate, gauges, rate, rates

TS = range(0, 30, 5)


def test_the_busy_share() -> None:
    zero = (0,) * 10
    assert busy_share(zero, (100, 0, 50, 800, 50, 0, 0, 0, 0, 0)) == 150
    # user has the time of virtual machines already
    assert busy_share(zero, (100, 0, 50, 800, 50, 0, 0, 0, 100, 0)) == 150
    # iowait went down by 20, and idle went up by the same amount
    assert busy_share((0, 0, 0, 0, 100, 0, 0, 0), (50, 0, 0, 70, 80, 0, 0, 0)) == 500
    assert busy_share(zero, zero) is None
    assert busy_share(zero, (1, 0, 0, None, 0, 0, 0, 0, 0, 0)) is None
    assert busy_share((10, 0, 0, 0, 0, 0, 0, 0), (5, 0, 0, 100, 0, 0, 0, 0)) == 0


def test_the_rate_rule() -> None:
    assert rate(100, 350, 10, 15) == 50
    assert rate(None, 350, 10, 15) is None
    assert rate(100, None, 10, 15) is None
    assert rate(350, 100, 10, 15) is None
    assert rate(100, 350, 10, 10) is None
    assert rate(100, 350, 10, 15, [10, 16]) == 50
    assert rate(100, 350, 10, 15, [15]) is None
    assert field_rate(1, (0, 10), (0, 20), 5) == 2
    assert field_rate(1, (0, None), (0, 20), 5) is None


def test_the_first_point_has_no_rate() -> None:
    assert rates(TS, [0, 50, 100, 200, 200, 250]) == [None, 10, 10, 20, 0, 10]
    assert rates([], []) == []
    assert rates([0], [7]) == [None]


def test_missing_points_get_the_rate_around_them() -> None:
    assert rates(TS, [0, 50, None, 150, 200, 250]) == [None, 10, 10, 10, 10, 10]
    assert rates(TS, [0, None, None, None, 200, 200]) == [None, 10, 10, 10, 10, 0]


def test_missing_points_at_the_ends_have_no_rate() -> None:
    assert rates(TS, [None, None, 100, 150, None, None]) == [None, None, None, 10, None, None]
    assert rates(TS, [None, None, 100, None, None, None]) == [None] * 6
    assert rates(TS, [None] * 6) == [None] * 6


def test_there_is_no_rate_across_a_reset() -> None:
    assert rates(TS, [0, 50, 100, 150, 200, 250], [15]) == [None, 10, 10, None, 10, 10]
    # The totals started again in the gap, although the value after it is higher
    assert rates(TS, [0, 50, None, None, 200, 250], [15]) == [None, 10, None, None, None, 10]
    assert rates(TS, [0, 50, 100, 150, 200, 250], [20, 10]) == [None, 10, None, 10, None, 10]
    # The values of the first point are from after the reset
    assert rates(TS, [0, 50, 100, 150, 200, 250], [0, 26]) == [None, 10, 10, 10, 10, 10]


def test_there_is_no_rate_when_a_total_goes_down() -> None:
    assert rates(TS, [500, 550, None, 0, 50, 100]) == [None, 10, None, None, 10, 10]


def test_the_busy_share_with_missing_points() -> None:
    rows: list[tuple[int | None, ...]] = [(second, 0, 0, 3 * second, 0, 0, 0, 0, 0, 0) for second in range(6)]
    assert busy_shares(TS, rows) == [None] + [250] * 5
    rows[2] = rows[3] = (None,) * 10
    assert busy_shares(TS, rows) == [None] + [250] * 5
    assert busy_shares(TS, rows, [10]) == [None, 250, None, None, None, 250]
    # A field after the first eight does not count
    assert busy_shares(TS, [(*row[:8], None, None) for row in rows]) == [None] + [250] * 5
    assert busy_shares(TS, [(None,) * 10] * 6) == [None] * 6


def test_a_gauge_fills_only_a_single_missing_point() -> None:
    assert gauges([1, None, 3, None, None, 6, None]) == [1, 1, 3, None, None, 6, None]
    assert gauges([None, 2, None, 4, None, 6]) == [None, 2, 2, 4, 4, 6]
    assert gauges([None]) == [None]
    assert gauges([]) == []
