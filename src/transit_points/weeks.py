"""Service calendars, and the choice of one representative non-holiday week per feed."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median

DAY = timedelta(days=1)
WEEKDAY_FIELDS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class NoRepresentativeWeek(Exception):
    pass


@dataclass(frozen=True)
class CalendarRow:
    service_id: str
    weekdays: tuple[bool, ...]  # Monday first
    start: date
    end: date


@dataclass(frozen=True)
class CalendarException:
    service_id: str
    day: date
    added: bool


def active_services(
    rows: Iterable[CalendarRow], exceptions: Iterable[CalendarException]
) -> dict[date, frozenset[str]]:
    """Service IDs running on each date: calendar.txt, then calendar_dates.txt on top."""
    active: dict[date, set[str]] = {}
    for row in rows:
        day = row.start
        while day <= row.end:
            if row.weekdays[day.weekday()]:
                active.setdefault(day, set()).add(row.service_id)
            day += DAY
    for exception in exceptions:
        services = active.setdefault(exception.day, set())
        if exception.added:
            services.add(exception.service_id)
        else:
            services.discard(exception.service_id)
    return {day: frozenset(services) for day, services in active.items()}


def _nth(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _observed(day: date) -> list[date]:
    shift = {5: -1, 6: 1}.get(day.weekday(), 0)
    return [day, day + shift * DAY]


def _easter(year: int) -> date:
    """Anonymous Gregorian algorithm."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


def unrepresentative_dates(year: int) -> dict[date, str]:
    """US holidays, the days transit agencies treat like holidays, and clock changes."""
    thanksgiving = _nth(year, 11, 3, 4)
    memorial = _nth(year, 6, 0, 1) - 7 * DAY
    election = _nth(year, 11, 0, 1) + DAY
    named = {
        _nth(year, 1, 0, 3): "Martin Luther King Jr. Day",
        _nth(year, 2, 0, 3): "Presidents' Day",
        _easter(year) - 2 * DAY: "Good Friday",
        _easter(year): "Easter",
        memorial: "Memorial Day",
        _nth(year, 9, 0, 1): "Labor Day",
        _nth(year, 10, 0, 2): "Columbus and Indigenous Peoples' Day",
        election: "Election Day",
        thanksgiving: "Thanksgiving",
        thanksgiving + DAY: "Day after Thanksgiving",
        _nth(year, 3, 6, 2): "Clocks go forward",
        _nth(year, 11, 6, 1): "Clocks go back",
    }
    for month, day, name in (
        (6, 19, "Juneteenth"),
        (7, 4, "Independence Day"),
        (11, 11, "Veterans Day"),
    ):
        for observed in _observed(date(year, month, day)):
            named[observed] = name
    for day in [date(year, 1, 1), *(date(year, 12, d) for d in range(24, 32))]:
        named[day] = "Christmas to New Year period"
    # January 1 falling on a weekend can be observed on a neighbouring weekday.
    for observed in _observed(date(year, 1, 1)):
        named.setdefault(observed, "New Year's Day (observed)")
    return named


def choose_week(
    trips_by_day: Mapping[date, int],
    reference: date,
    lookback_days: int = 1,
    max_deviation: float = 0.10,
) -> date:
    """Pick the Monday of a representative week.

    Rules: the feed covers the whole week and the lookback days before it (their trips can run
    past midnight into Monday); none of those days is a holiday; and no day is unusually far
    from the median for its day of the week. The first such week starting on or after the
    reference date wins, otherwise the latest one before it.
    """
    if not trips_by_day:
        raise NoRepresentativeWeek("the feed has no service dates")
    first, last = min(trips_by_day), max(trips_by_day)
    skip: dict[date, str] = {}
    for year in range(first.year - 1, last.year + 2):
        skip |= unrepresentative_dates(year)

    by_weekday: dict[int, list[int]] = {}
    day = first
    while day <= last:
        if day not in skip:
            by_weekday.setdefault(day.weekday(), []).append(trips_by_day.get(day, 0))
        day += DAY
    typical = {weekday: median(counts) for weekday, counts in by_weekday.items()}

    def is_representative(monday: date) -> bool:
        for offset in range(-lookback_days, 7):
            current = monday + offset * DAY
            if current in skip:
                return False
            usual = typical[current.weekday()]
            if abs(trips_by_day.get(current, 0) - usual) > max_deviation * usual:
                return False
        return True

    monday = first + lookback_days * DAY
    monday += timedelta(days=-monday.weekday() % 7)
    candidates = []
    while monday + 6 * DAY <= last:
        if is_representative(monday):
            candidates.append(monday)
        monday += 7 * DAY
    if not candidates:
        raise NoRepresentativeWeek(f"no full non-holiday week between {first} and {last}")
    upcoming = [m for m in candidates if m >= reference]
    return upcoming[0] if upcoming else candidates[-1]
