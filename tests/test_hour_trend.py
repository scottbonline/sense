from datetime import datetime, timedelta, timezone

import pytest

from sense_energy import ASyncSenseable, Scale

DAY_START = datetime(2024, 6, 1, 7, tzinfo=timezone.utc)


def _responses(nets, to_grid, from_grid):
    usage = {
        "start": DAY_START.isoformat(),
        "consumption": {
            "usage_total_kwh": 10.0,
            "usage_breakdown_kwh": [1.0] * len(nets),
        },
        "device_breakdown": [],
    }
    solar = {
        "start": DAY_START.isoformat(),
        "total": {"to_grid_kwh": to_grid, "from_grid_kwh": from_grid},
        "breakdown": {"net_kwh": nets, "production_kwh": [0.0] * len(nets)},
    }
    return usage, solar


async def _fetch_hour(nets, to_grid, from_grid, index):
    sense = ASyncSenseable()
    sense.sense_monitor_id = "1"
    sense._monitor = {"solar_configured": True}
    usage, solar = _responses(nets, to_grid, from_grid)

    async def api_call(url, payload={}, retry=False):
        return solar if "/solar" in url else usage

    sense._api_call = api_call
    await sense.get_trend_data(Scale.HOUR, DAY_START + timedelta(hours=index))
    return sense


@pytest.mark.asyncio
async def test_netted_grid_energy():
    # The third hour imported 0.5 net but also exported 0.3 inside the hour.
    sense = await _fetch_hour([-1.0, 2.0, -0.5, None], 2.3, 1.8, 2)

    assert sense.get_stat(Scale.HOUR, "netted_to_grid") == pytest.approx(0.3)
    assert sense.get_stat(Scale.HOUR, "netted_from_grid") == pytest.approx(0.3)
    assert sense.netted_grid(Scale.HOUR) == pytest.approx(0.3)
    assert sense.get_stat(Scale.HOUR, "net_production") == -0.5


@pytest.mark.asyncio
async def test_netted_difference_between_fetches():
    earlier = await _fetch_hour([-1.0, 2.0, None, None], 2.0, 1.0, 1)
    later = await _fetch_hour([-1.0, 2.0, -0.5, None], 2.3, 1.8, 2)

    netted_to = later.get_stat(Scale.HOUR, "netted_to_grid") - earlier.get_stat(
        Scale.HOUR, "netted_to_grid"
    )
    netted_from = later.get_stat(
        Scale.HOUR, "netted_from_grid"
    ) - earlier.get_stat(Scale.HOUR, "netted_from_grid")
    net = later.get_stat(Scale.HOUR, "net_production")
    to_grid = max(0.0, net) + netted_to
    from_grid = max(0.0, -net) + netted_from

    assert to_grid == pytest.approx(0.3)
    assert from_grid == pytest.approx(0.8)
    assert from_grid - to_grid == pytest.approx(-net)


@pytest.mark.asyncio
async def test_netted_without_day_total():
    sense = await _fetch_hour([-1.0, 2.0], None, None, 1)

    assert sense._trend_data[Scale.HOUR]["netted_to_grid"] is None
    assert sense._trend_data[Scale.HOUR]["netted_from_grid"] is None
    assert sense.get_stat(Scale.HOUR, "to_grid") == 2.0
