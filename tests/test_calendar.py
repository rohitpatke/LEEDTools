from datetime import date, timedelta

import pytest

from transit_points.weeks import (
    CalendarException,
    CalendarRow,
    NoRepresentativeWeek,
    active_services,
    choose_week,
    unrepresentative_dates,
)

DAY = timedelta(days=1)
WEEKDAYS = (True,) * 5 + (False,) * 2


def days(start, end, trips=lambda d: 100):
    return {start + i * DAY: trips(start + i * DAY) for i in range((end - start).days + 1)}


def test_calendar_respects_weekdays_and_inclusive_ends():
    row = CalendarRow("WK", WEEKDAYS, date(2026, 5, 4), date(2026, 5, 8))
    assert sorted(active_services([row], [])) == [date(2026, 5, 4) + i * DAY for i in range(5)]


def test_calendar_dates_add_and_remove():
    row = CalendarRow("WK", WEEKDAYS, date(2026, 5, 4), date(2026, 5, 8))
    memorial = date(2026, 5, 6)
    active = active_services(
        [row],
        [
            CalendarException("WK", memorial, added=False),
            CalendarException("SU", memorial, added=True),
            CalendarException("X", date(2026, 5, 9), added=True),
        ],
    )
    assert active[memorial] == {"SU"}
    assert active[date(2026, 5, 9)] == {"X"}
    assert active[date(2026, 5, 5)] == {"WK"}


def test_calendar_dates_alone_is_enough():
    active = active_services([], [CalendarException("A", date(2026, 5, 4), added=True)])
    assert active == {date(2026, 5, 4): {"A"}}


@pytest.mark.parametrize(
    ("day", "name"),
    [
        (date(2026, 11, 26), "Thanksgiving"),
        (date(2026, 11, 27), "Day after Thanksgiving"),
        (date(2026, 5, 25), "Memorial Day"),
        (date(2027, 1, 18), "Martin Luther King Jr. Day"),
        (date(2026, 9, 7), "Labor Day"),
        (date(2026, 11, 3), "Election Day"),
        (date(2026, 4, 3), "Good Friday"),
        (date(2027, 3, 28), "Easter"),
        (date(2026, 7, 3), "Independence Day"),  # July 4 is a Saturday
        (date(2027, 7, 5), "Independence Day"),  # July 4 is a Sunday
        (date(2026, 12, 29), "Christmas to New Year period"),
        (date(2026, 3, 8), "Clocks go forward"),
    ],
)
def test_holidays(day, name):
    assert unrepresentative_dates(day.year)[day] == name


def test_week_is_the_first_ordinary_one_after_the_reference():
    feed = days(date(2026, 12, 1), date(2027, 1, 31))
    assert choose_week(feed, date(2026, 12, 27)) == date(2027, 1, 4)


def test_week_falls_back_to_the_latest_past_one():
    feed = days(date(2026, 10, 9), date(2027, 1, 2))
    assert choose_week(feed, date(2026, 12, 27)) == date(2026, 12, 14)


def test_week_skips_days_that_run_unusual_service():
    odd = date(2026, 5, 13)
    feed = days(date(2026, 5, 1), date(2026, 6, 15), lambda d: 40 if d == odd else 100)
    assert choose_week(feed, date(2026, 5, 11)) == date(2026, 5, 18)


def test_week_needs_the_sunday_before_it():
    feed = days(date(2026, 5, 4), date(2026, 5, 17))
    assert choose_week(feed, date(2026, 5, 4)) == date(2026, 5, 11)


def test_a_day_with_no_service_is_still_part_of_the_week():
    feed = {d: n for d, n in days(date(2026, 5, 1), date(2026, 5, 31)).items() if d.weekday() < 5}
    assert choose_week(feed, date(2026, 5, 4)) == date(2026, 5, 4)


def test_no_ordinary_week_is_an_error():
    with pytest.raises(NoRepresentativeWeek):
        choose_week(days(date(2026, 12, 23), date(2027, 1, 3)), date(2026, 12, 27))
