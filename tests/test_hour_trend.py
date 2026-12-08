from datetime import datetime, timedelta, timezone

import pytest

from sense_energy import ASyncSenseable, Scale, Senseable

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


def _day_client(sense, usage, solar, solar_configured=True):
    sense.sense_monitor_id = "1"
    sense._monitor = {"solar_configured": solar_configured}
    calls = []

    def api_call(url, payload={}, retry=False):
        calls.append(url)
        return solar if "/solar" in url else usage

    return calls, api_call


@pytest.mark.asyncio
async def test_hourly_trends_of_a_day():
    sense = ASyncSenseable()
    usage, solar = _responses([-1.0, 2.0, -0.5, None], 2.3, 1.8)
    calls, api_call = _day_client(sense, usage, solar)

    async def async_api_call(url, payload={}, retry=False):
        return api_call(url, payload, retry)

    sense._api_call = async_api_call
    hours = await sense.get_hourly_trends(DAY_START + timedelta(hours=2))

    assert len(calls) == 2
    assert list(hours) == [DAY_START + timedelta(hours=index) for index in range(4)]
    assert all(hour.tzinfo == timezone.utc for hour in hours)
    third = hours[DAY_START + timedelta(hours=2)]
    assert third.start == DAY_START + timedelta(hours=2)
    assert third.consumption == 1.0
    assert third.net_production == -0.5
    # Every hour of one response reads the same day-to-date netted energy.
    assert [hour.netted_grid for hour in hours.values()] == pytest.approx([0.3] * 4)
    assert hours[DAY_START + timedelta(hours=3)].net_production == 0.0


@pytest.mark.asyncio
async def test_hourly_trends_leave_out_hours_to_come():
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    day_start = now - timedelta(hours=2)
    usage, solar = _responses([0.5, 0.5] + [0.0] * 22, 1.0, 0.0)
    usage["start"] = solar["start"] = day_start.isoformat()
    sense = ASyncSenseable()
    _, api_call = _day_client(sense, usage, solar)

    async def async_api_call(url, payload={}, retry=False):
        return api_call(url, payload, retry)

    sense._api_call = async_api_call
    hours = await sense.get_hourly_trends()

    # The hour in progress is the last one.
    assert list(hours) == [day_start + timedelta(hours=index) for index in range(3)]


@pytest.mark.asyncio
async def test_hourly_trends_without_solar():
    sense = ASyncSenseable()
    usage, _ = _responses([0.0, 0.0], None, None)
    calls, api_call = _day_client(sense, usage, None, solar_configured=False)

    async def async_api_call(url, payload={}, retry=False):
        return api_call(url, payload, retry)

    sense._api_call = async_api_call
    hours = await sense.get_hourly_trends(DAY_START)

    assert len(calls) == 1
    assert [
        (hour.consumption, hour.production, hour.net_production, hour.netted_grid)
        for hour in hours.values()
    ] == [(1.0, 0, 0, 0), (1.0, 0, 0, 0)]


@pytest.mark.asyncio
async def test_hourly_trends_of_an_unreadable_day():
    sense = ASyncSenseable()
    calls, api_call = _day_client(sense, {"start": "not a date"}, None)

    async def async_api_call(url, payload={}, retry=False):
        return api_call(url, payload, retry)

    sense._api_call = async_api_call

    assert await sense.get_hourly_trends(DAY_START) == {}


def test_hourly_trends_sync():
    sense = Senseable()
    usage, solar = _responses([-1.0, 2.0], 2.0, 1.0)
    calls, sense._api_call = _day_client(sense, usage, solar)

    hours = sense.get_hourly_trends(DAY_START)

    assert len(calls) == 2
    assert [hour.net_production for hour in hours.values()] == [-1.0, 2.0]
