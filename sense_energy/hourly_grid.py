"""Hourly grid import and export worked out from Sense's netted grid energy."""

from datetime import datetime, timedelta, timezone, tzinfo
from typing import Dict, Iterable, Mapping, Optional, Tuple, Union
from zoneinfo import ZoneInfo


def _hours_since(day_start: datetime, hour: datetime) -> int:
    """Return how many hours of the day there are up to and including hour."""
    return round((hour - day_start) / timedelta(hours=1)) + 1


class HourlyGridFlow:
    """Work out each hour's grid import and export.

    Sense has no hourly grid import or export, only the hourly net. Its day-to-date
    totals do include grid energy that flowed both ways within an hour, which the
    net cancels out (the ``netted_to_grid`` and ``netted_from_grid`` stats). Each
    hour's grid values are its net plus how much that netted energy grew since the
    hour before it was fetched, so every hour balances against its net and the day
    adds up to Sense's own totals.

    The readings must outlive a restart for the growth to be known, so they are
    exposed through ``readings`` and passed back in to the constructor.
    """

    def __init__(
        self,
        time_zone: Union[str, tzinfo, None] = None,
        readings: Optional[Mapping[datetime, float]] = None,
    ) -> None:
        """Initialize with the monitor's time zone and any saved readings.

        Hours are datetimes at the start of a UTC hour. Without a time zone, days
        are UTC days.
        """
        if isinstance(time_zone, str):
            time_zone = ZoneInfo(time_zone) if time_zone else None
        self._time_zone: tzinfo = time_zone or timezone.utc
        self._readings: Dict[datetime, float] = dict(readings or {})

    @property
    def readings(self) -> Dict[datetime, float]:
        """Return the day's netted grid energy as read when each hour was fetched."""
        return dict(self._readings)

    def __contains__(self, hour: datetime) -> bool:
        return hour in self._readings

    def record(self, readings: Mapping[datetime, float]) -> None:
        """Record the netted readings of hours fetched together.

        Hours already recorded keep their reading. Hours fetched together read the
        same day-to-date value, so the day's first reading is spread over them.
        """
        fresh = []
        for hour in sorted(readings):
            if hour not in self._readings:
                self._readings[hour] = self._clamped(hour, readings[hour])
                fresh.append(hour)
        self._spread_day_snapshot(fresh)

    def grid(self, hour: datetime, net: float) -> Tuple[float, float]:
        """Return the recorded hour's grid export and import for its net."""
        return self._with_net(net, self._hidden(hour, self._readings))

    def provisional(
        self, hour: datetime, net: float, netted: float
    ) -> Tuple[float, float]:
        """Return an unsettled hour's grid export and import without recording it."""
        readings = {**self._readings, hour: self._clamped(hour, netted)}
        return self._with_net(net, self._hidden(hour, readings))

    def discard(self, hour: datetime) -> None:
        """Forget an hour's reading, as when it turns out to be unsettled."""
        self._readings.pop(hour, None)

    def prune(self, before: datetime) -> None:
        """Forget the readings of the hours before the given time."""
        for hour in [hour for hour in self._readings if hour < before]:
            del self._readings[hour]

    def day_start(self, hour: datetime) -> datetime:
        """Return the start of the monitor's local day containing hour, in UTC."""
        local = hour.astimezone(self._time_zone).replace(hour=0)
        return local.astimezone(timezone.utc)

    @staticmethod
    def _with_net(net: float, hidden: float) -> Tuple[float, float]:
        return max(0.0, net) + hidden, max(0.0, -net) + hidden

    def _same_day(self, hour: datetime, readings: Iterable[datetime]) -> list:
        day_start = self.day_start(hour)
        return sorted(other for other in readings if self.day_start(other) == day_start)

    def _clamped(self, hour: datetime, netted: float) -> float:
        """Keep a reading between those of the hours around it on the same day."""
        same_day = self._same_day(hour, self._readings)
        # Rounding can make the reading dip, and an hour backfilled late must not
        # take energy the hours after it already have.
        if earlier := [other for other in same_day if other < hour]:
            netted = max(netted, self._readings[earlier[-1]])
        if later := [other for other in same_day if other > hour]:
            netted = min(netted, self._readings[later[0]])
        return netted

    def _spread_day_snapshot(self, fresh: list) -> None:
        """Spread a day's first reading evenly over the fresh hours sharing it."""
        fresh_hours = set(fresh)
        for hour in fresh:
            same_day = self._same_day(hour, self._readings)
            if same_day[0] != hour:
                continue
            day_start = self.day_start(hour)
            reading = self._readings[hour]
            shared = []
            for other in same_day:
                if other not in fresh_hours or self._readings[other] != reading:
                    break
                shared.append(other)
            hours_through = _hours_since(day_start, shared[-1])
            for other in shared:
                self._readings[other] = (
                    reading * _hours_since(day_start, other) / hours_through
                )

    def _hidden(self, hour: datetime, readings: Mapping[datetime, float]) -> float:
        """Return the grid energy that flowed each way within the hour.

        That is how much the day's netted energy grew since the hour before it was
        fetched. Without an earlier reading from the same day, the hour gets an even
        share of the day so far.
        """
        reading = readings[hour]
        if earlier := [
            other for other in self._same_day(hour, readings) if other < hour
        ]:
            return max(0.0, reading - readings[earlier[-1]])
        return reading / _hours_since(self.day_start(hour), hour)
