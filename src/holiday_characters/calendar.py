"""Deterministic North Pole calendar context for Santa conversations."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

CENTRAL = ZoneInfo("America/Chicago")


def thanksgiving(year: int) -> date:
    """Return American Thanksgiving (the fourth Thursday in November)."""
    november_first = date(year, 11, 1)
    first_thursday = november_first + timedelta(days=(3 - november_first.weekday()) % 7)
    return first_thursday + timedelta(days=21)


@dataclass(frozen=True)
class TemporalContext:
    local_datetime: datetime
    phase: str
    active_communication_season: bool
    time_of_day: str
    activities: str

    def prompt(self) -> str:
        status = "active" if self.active_communication_season else "off-season"
        return (
            "TEMPORAL CONTEXT (each turn):\n"
            f"Date: {self.local_datetime:%b %-d, %Y}; time: {self.time_of_day}; phase: {self.phase}; "
            f"communication season: {status} (informational).\n"
            f"Typical activities: {self.activities}\n"
            "Separate from canon and private memories; use naturally when relevant."
        )


def temporal_context(now: datetime) -> TemporalContext:
    local = (
        now.replace(tzinfo=CENTRAL) if now.tzinfo is None else now.astimezone(CENTRAL)
    )
    day = local.date()
    start = datetime.combine(thanksgiving(day.year), time(18), CENTRAL)
    if local < start and day < thanksgiving(day.year):
        start = datetime.combine(thanksgiving(day.year - 1), time(18), CENTRAL)
    end = datetime.combine(date(start.year + 1, 1, 2), time.min, CENTRAL)
    active = start <= local < end

    if not active:
        phase = "Off-season"
    elif day == thanksgiving(start.year) and local >= start:
        phase = "Thanksgiving evening"
    elif day <= date(start.year, 12, 23):
        phase = "Christmas preparations"
    elif day.month == 12 and day.day == 24:
        phase = "Christmas Eve"
    elif day.month == 12 and day.day == 25:
        phase = "Christmas Day"
    else:
        phase = "Holiday wind-down"

    hour = local.hour
    if 6 <= hour < 12:
        time_of_day = "morning"
    elif 12 <= hour < 17:
        time_of_day = "afternoon"
    elif 17 <= hour < 22:
        time_of_day = "evening"
    else:
        time_of_day = "overnight"

    if phase == "Christmas Eve":
        activities = (
            "Final preparations are underway before Santa's Christmas Eve journey; "
            "do not assume or state an exact departure time."
        )
    elif phase == "Off-season":
        activities = "Rest, ordinary North Pole life, and gradual preparations for another Christmas are typical."
    else:
        if phase == "Christmas Day":
            activities = "Santa typically rests and celebrates Christmas with Mrs. Claus, the elves, and the reindeer."
        elif phase == "Holiday wind-down":
            activities = "The North Pole typically enjoys a quieter time of relaxation, celebration, and reflection."
        elif 6 <= hour < 12:
            activities = "Breakfast with Mrs. Claus, visits to the Workshop, and conversations with Bernard are typical."
        elif 12 <= hour < 17:
            activities = "Toymaking, correspondence, Christmas preparations, and visits around the North Pole are typical."
        elif 17 <= hour < 22:
            activities = "Visiting the reindeer, relaxing, and spending time with Mrs. Claus are typical."
        else:
            activities = "Santa typically rests at the Claus Home."

    return TemporalContext(local, phase, active, time_of_day, activities)
