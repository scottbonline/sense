from datetime import datetime, timedelta, timezone

import pytest

from sense_energy import HourlyGridFlow

DAY = datetime(2026, 1, 15, tzinfo=timezone.utc)


def hour(index):
    return DAY + timedelta(hours=index)


def hidden(flow, index):
    to_grid, from_grid = flow.grid(hour(index), 0.0)
    assert to_grid == from_grid
    return to_grid


def test_growth_between_fetches():
    flow = HourlyGridFlow()
    for index, reading in ((4, 1.0), (5, 1.5), (6, 2.0)):
        flow.record({hour(index): reading})

    # The first hour of the day read takes an even share of the day so far.
    assert [hidden(flow, index) for index in (4, 5, 6)] == pytest.approx(
        [0.2, 0.5, 0.5]
    )


def test_grid_balances_against_the_net():
    flow = HourlyGridFlow()
    flow.record({hour(0): 0.0, hour(1): 0.0})
    flow.record({hour(2): 0.3})

    assert flow.grid(hour(2), 1.5) == pytest.approx((1.8, 0.3))
    assert flow.grid(hour(2), -0.5) == pytest.approx((0.3, 0.8))


def test_hours_read_together_share_the_day_snapshot():
    flow = HourlyGridFlow()
    flow.record({hour(index): 2.5 for index in range(4, 10)})

    assert [hidden(flow, index) for index in range(4, 10)] == pytest.approx(
        [0.25] * 6
    )


def test_snapshot_is_not_spread_over_hours_already_recorded():
    flow = HourlyGridFlow(readings={hour(4): 0.5})
    flow.record({hour(4): 9.0, hour(5): 3.0})

    assert flow.readings == {hour(4): 0.5, hour(5): 3.0}
    assert hidden(flow, 5) == pytest.approx(2.5)


def test_reading_that_dips_is_raised_to_the_hour_before():
    flow = HourlyGridFlow()
    flow.record({hour(0): 1.0})
    flow.record({hour(1): 0.99})

    assert hidden(flow, 1) == 0.0


def test_hour_filled_late_takes_its_share_from_the_next_hour():
    flow = HourlyGridFlow()
    flow.record({hour(4): 1.0})
    flow.record({hour(6): 2.0})
    # Read after 06:00, so it includes netted energy 06:00 was already given.
    flow.record({hour(5): 5.0})

    assert [hidden(flow, index) for index in (4, 5, 6)] == pytest.approx(
        [0.2, 1.0, 0.0]
    )


def test_provisional_is_not_recorded():
    flow = HourlyGridFlow()
    flow.record({hour(8): 2.25})

    assert flow.provisional(hour(9), 0.0, 3.0) == pytest.approx((0.75, 0.75))
    # A dipping in-progress reading is clamped too.
    assert flow.provisional(hour(9), 0.0, 2.0) == pytest.approx((0.0, 0.0))
    assert hour(9) not in flow


def test_days_are_the_monitor_local_days():
    flow = HourlyGridFlow("America/Los_Angeles")
    # 08:00 UTC is midnight in Los Angeles in January.
    flow.record({hour(7): 4.0})
    flow.record({hour(8): 0.3})

    assert flow.day_start(hour(7)) == hour(-16)
    assert flow.day_start(hour(8)) == hour(8)
    assert hidden(flow, 8) == pytest.approx(0.3)


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        ((2026, 3, 8, 12), (2026, 3, 8, 8)),
        ((2026, 3, 9, 12), (2026, 3, 9, 7)),
        ((2026, 11, 1, 12), (2026, 11, 1, 7)),
        ((2026, 11, 2, 12), (2026, 11, 2, 8)),
    ],
)
def test_day_start_across_dst(moment, expected):
    flow = HourlyGridFlow("America/Los_Angeles")

    assert flow.day_start(datetime(*moment, tzinfo=timezone.utc)) == datetime(
        *expected, tzinfo=timezone.utc
    )


def test_dst_day_shares_by_its_real_hours():
    flow = HourlyGridFlow("America/Los_Angeles")
    # Five hours after the 08:00 UTC midnight of the day the clocks go forward.
    moment = datetime(2026, 3, 8, 12, tzinfo=timezone.utc)
    flow.record({moment: 1.0})

    assert flow.grid(moment, 0.0) == pytest.approx((0.2, 0.2))


@pytest.mark.parametrize("time_zone", [None, ""])
def test_without_a_time_zone_days_are_utc(time_zone):
    assert HourlyGridFlow(time_zone).day_start(hour(13)) == DAY


def test_readings_survive_a_restart():
    flow = HourlyGridFlow()
    flow.record({hour(4): 1.0})
    flow.record({hour(5): 1.5})

    restored = HourlyGridFlow(readings=flow.readings)
    restored.record({hour(6): 2.5})

    assert [hidden(restored, index) for index in (4, 5, 6)] == pytest.approx(
        [0.2, 0.5, 1.0]
    )


def test_readings_is_a_copy():
    flow = HourlyGridFlow()
    flow.readings[hour(0)] = 1.0

    assert hour(0) not in flow


def test_discard_and_prune():
    flow = HourlyGridFlow()
    flow.record({hour(index): float(index) for index in range(4)})
    flow.discard(hour(3))
    flow.prune(hour(2))

    assert list(flow.readings) == [hour(2)]
