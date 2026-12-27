import pytest
from gtfs import MONDAY, WEEK, Builder, table

FAR = ("far", "31:00:00")


def only(result):
    assert len(result.routes) == 1
    return result.routes[0]


# After midnight


def test_after_midnight_trip_counts_on_the_next_calendar_day(tmp_path):
    b = Builder()
    b.trip("1", "WK", [("A", "25:10:00"), FAR])
    route = only(b.count(tmp_path, "A"))
    # Monday to Friday service leaves at 01:10 on Tuesday to Saturday.
    assert route.by_day == (0, 1, 1, 1, 1, 1, 0)
    assert route.departures[5] == (4200,)


def test_sunday_night_runs_into_monday(tmp_path):
    b = Builder()
    b.trip("1", "SU", [("A", "24:00:00"), FAR])
    assert only(b.count(tmp_path, "A")).by_day == (1, 0, 0, 0, 0, 0, 0)


def test_last_second_before_midnight_stays_on_its_day(tmp_path):
    b = Builder()
    b.trip("1", "SA", [("A", "23:59:59"), FAR])
    assert only(b.count(tmp_path, "A")).by_day == (0, 0, 0, 0, 0, 1, 0)


def test_trip_two_days_later(tmp_path):
    b = Builder()
    b.trip("1", "SA", [("A", "48:05:00"), ("far", "49:00:00")])
    assert only(b.count(tmp_path, "A")).by_day == (1, 0, 0, 0, 0, 0, 0)


# Calendars through the whole pipeline


def test_calendar_dates_only_feed(tmp_path):
    from datetime import timedelta

    b = Builder()
    b.trip("1", "D", [("A", "08:00:00"), FAR])
    del b.files["calendar.txt"]
    b.files["calendar_dates.txt"] = table(
        [
            {
                "service_id": "D",
                "date": f"{MONDAY + timedelta(days=i):%Y%m%d}",
                "exception_type": "1",
            }
            for i in range(-10, 20)
        ]
    )
    assert only(b.count(tmp_path, "A")).by_day == (1,) * 7


def test_holiday_week_is_not_used(tmp_path):
    from datetime import date

    b = Builder()
    b.trip("1", "WK", [("A", "08:00:00"), FAR])
    b.files["calendar_dates.txt"] = table(
        [{"service_id": "WK", "date": "20260525", "exception_type": "2"}]
    )
    _, info = b.ingest(tmp_path, reference=date(2026, 5, 25))
    assert info.week_start == date(2026, 6, 1)


# One stop and one direction per route


def test_one_stop_per_route(tmp_path):
    b = Builder()
    for hour in ("08", "09", "10"):
        b.trip("1", "WK", [("A", f"{hour}:00:00"), ("B", f"{hour}:05:00"), FAR])
    b.trip("1", "WK", [("B", "11:05:00"), FAR])  # a short trip that skips A
    result = b.count(tmp_path, "A", "B")
    route = only(result)
    assert (route.station_id, route.by_day[0]) == ("B", 4)
    assert result.totals_by_day[0] == 4
    assert [(e.station_id, e.reason) for e in result.excluded] == [
        ("A", "route 1 is already counted at Stop B")
    ]


def test_equal_stops_prefer_the_closer_one(tmp_path):
    b = Builder()
    b.trip("1", "WK", [("A", "08:00:00"), ("B", "08:05:00"), FAR])
    assert only(b.count(tmp_path, ("A", 0.2), ("B", 0.1))).station_id == "B"


def test_platforms_of_one_station_are_one_stop(tmp_path):
    b = Builder()
    b.stop("S")
    b.stop("S1", parent="S")
    b.stop("S2", parent="S")
    b.trip("L", "WK", [("S1", "08:00:00"), FAR], kind="1")
    b.trip("L", "WK", [("S2", "09:00:00"), FAR], kind="1")
    route = only(b.count(tmp_path, "S"))
    assert (route.stop_name, route.by_day[0]) == ("Stop S", 2)


def two_way(b):
    b.every("1", "WK", "A", 10, "0")
    b.every("1", "WK", "A2", 7, "1")


def test_one_direction_per_route_uses_the_lower_by_default(tmp_path):
    b = Builder()
    two_way(b)
    route = only(b.count(tmp_path, "A", "A2"))
    assert (route.direction_id, route.by_day[0]) == ("1", 7)
    assert route.other_direction_by_day[0] == 10


def test_direction_setting(tmp_path):
    b = Builder()
    two_way(b)
    assert only(b.count(tmp_path, "A", "A2", direction_choice="higher")).by_day[0] == 10


def test_each_route_at_a_shared_stop_counts(tmp_path):
    b = Builder()
    b.every("1", "WK", "A", 3)
    b.every("2", "WK", "A", 4)
    assert b.count(tmp_path, "A").totals_by_day[0] == 7


def test_v4_needs_both_directions(tmp_path):
    b = Builder()
    b.every("1", "WK", "A", 3)
    b.every("2", "WK", "A", 4, "0")
    b.every("2", "WK", "A2", 5, "1")
    result = b.count(tmp_path / "v4", "A", "A2", version="v4")
    assert [(r.route, r.by_day[0]) for r in result.routes] == [("2", 4)]
    assert result.excluded[0].reason == "no service in both directions within the distance limit"
    for version in ("v4.1", "v5"):
        assert len(b.count(tmp_path / version, "A", "A2", version=version).routes) == 2


def test_v4_terminal_counts_as_two_way(tmp_path):
    """At the end of the line one direction only lets riders off. The route is still two-way."""
    b = Builder()
    b.trip("1", "WK", [("A", "08:00:00"), FAR], "0")
    b.trip("1", "WK", [("far", "08:00:00"), ("A", "09:00:00")], "1")
    route = only(b.count(tmp_path, "A", version="v4"))
    assert (route.direction_id, route.by_day[0]) == ("0", 1)


def test_missing_directions_come_from_the_two_ends_of_the_line(tmp_path):
    b = Builder()
    b.trip("F", "WK", [("A", "08:00:00"), ("B", "08:25:00")], "", kind="4")
    b.trip("F", "WK", [("A", "10:00:00"), ("B", "10:25:00")], "", kind="4")
    b.trip("F", "WK", [("B", "09:00:00"), ("A", "09:25:00")], "", kind="4")
    route = only(b.count(tmp_path, "A", version="v4"))
    assert (route.by_day[0], route.other_direction_by_day[0]) == (1, 2)


def test_missing_directions_ignore_trips_that_never_run(tmp_path):
    """NYC DOT lists St. George to St. George trips under a service with no dates."""
    b = Builder(WEEK | {"SPARE": "0000000"})
    b.trip("F", "WK", [("A", "08:00:00"), ("B", "08:25:00")], "", kind="4")
    b.trip("F", "WK", [("B", "09:00:00"), ("A", "09:25:00")], "", kind="4")
    b.trip("F", "SPARE", [("A", "10:00:00"), ("A", "10:50:00")], "", kind="4")
    assert only(b.count(tmp_path, "A", version="v4")).by_day[0] == 1


def test_unclear_missing_directions_stay_one_direction(tmp_path):
    b = Builder()
    b.trip("F", "WK", [("A", "08:00:00"), ("B", "08:25:00")], "")
    b.trip("F", "WK", [("B", "09:00:00"), ("A", "09:25:00"), ("C", "09:30:00")], "")
    assert b.count(tmp_path / "v4", "A", "B", version="v4").routes == []
    assert "no clear direction" in b.ingest(tmp_path / "again")[1].warnings[0]


# What is a trip


def test_drop_off_only_and_last_stop_count_unless_configured(tmp_path):
    b = Builder()
    b.trip("1", "WK", [("X", "07:00:00"), ("A", "08:00:00", "1", "0"), FAR])
    b.trip("2", "WK", [("X", "07:00:00"), ("A", "08:00:00")])
    counted = b.count(tmp_path / "all", "A").routes
    assert [(r.by_day[0], r.drop_off_only_by_day[0]) for r in counted] == [(1, 1), (1, 1)]
    result = b.count(tmp_path / "boarding", "A", count_requires_boarding=True)
    assert result.routes == []
    assert {e.reason for e in result.excluded} == {
        "riders cannot board here (drop-off only or last stop)"
    }


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [("bus1", "bus2", 2), ("bus1", "bus1", 1), ("", "", 1)],
    ids=["two vehicles", "one vehicle listed twice", "no vehicle named"],
)
def test_same_minute_trips(tmp_path, first, second, expected):
    b = Builder()
    for block in (first, second):
        b.trip("1", "WK", [("A", "08:00:00"), FAR], block=block)
    assert only(b.count(tmp_path / "a", "A")).by_day[0] == expected
    collapsed = b.count(tmp_path / "b", "A", collapse_identical_departures=True)
    assert only(collapsed).by_day[0] == 1


def test_trips_that_part_later_are_two_trips(tmp_path):
    b = Builder()
    b.trip("1", "WK", [("A", "08:00:00"), FAR])
    b.trip("1", "WK", [("A", "08:00:00"), ("B", "08:10:00"), FAR])
    assert only(b.count(tmp_path, "A")).by_day[0] == 2


def test_a_loop_is_one_trip_at_the_stop_where_it_starts_and_ends(tmp_path):
    b = Builder()
    b.trip("1", "WK", [("A", "08:00:00"), ("B", "08:10:00"), ("A", "08:20:00")])
    route = only(b.count(tmp_path, "A"))
    assert (route.by_day[0], route.departures[0]) == (1, (28800,))


def test_platforms_listed_as_separate_stops_can_be_joined(tmp_path):
    b = Builder()
    b.trip("1", "WK", [("P1", "08:00:00"), FAR], kind="1")
    b.trip("1", "WK", [("P2", "09:00:00"), FAR], kind="1")
    for n in ("P1", "P2"):
        b.stops[n]["stop_name"] = "Same Station"
    assert only(b.count(tmp_path / "apart", "P1", "P2")).by_day[0] == 1
    joined = b.count(tmp_path / "joined", "P1", feed={"merge_same_name_stops": True})
    assert only(joined).by_day[0] == 2


def test_aerial_tram_limit_is_a_setting(tmp_path):
    b = Builder()
    b.every("T", "WK", "A", 3, kind="0")
    stop, tram = ("A", 0.4), {"route_types": {"0": "aerial_tram"}}
    assert b.count(tmp_path / "short", stop, feed=tram).routes == []
    long = b.count(tmp_path / "long", stop, feed=tram, roosevelt_island_tram_is_rail=True)
    assert only(long).by_day[0] == 3


def test_frequencies_are_expanded(tmp_path):
    b = Builder()
    trip = b.trip("1", "WK", [("X", "00:00:00"), ("A", "00:10:00"), ("far", "00:20:00")])
    b.files["frequencies.txt"] = table(
        [{"trip_id": trip, "start_time": "06:00:00", "end_time": "07:00:00", "headway_secs": 900}]
    )
    assert only(b.count(tmp_path, "A")).departures[0] == (22200, 23100, 24000, 24900)


def test_closest_stop_is_used_by_default(tmp_path):
    b = Builder()
    b.every("1", "WK", "A", 3)
    b.every("1", "WK", "B", 5)
    stops = ("A", 0.1), ("B", 0.2)
    assert only(b.count(tmp_path / "closest", *stops)).by_day[0] == 3
    assert only(b.count(tmp_path / "most", *stops, stop_choice="most_trips")).by_day[0] == 5


def test_closest_stop_must_be_one_riders_can_use(tmp_path):
    b = Builder()
    b.trip("1", "WK", [("X", "07:00:00"), ("A", "08:00:00", "1", "1"), ("B", "08:05:00"), FAR])
    assert only(b.count(tmp_path, ("A", 0.1), ("B", 0.2))).station_id == "B"


# Which day


def test_weekday_is_the_fewest_and_weekend_the_most(tmp_path):
    b = Builder({"WK": "1111100", "MTWF": "1110100", "SA": "0000010", "SU": "0000001"})
    b.every("1", "WK", "A", 5)
    b.every("2", "MTWF", "A", 2)
    b.every("1", "SA", "A", 3)
    b.every("1", "SU", "A", 4)
    result = b.count(tmp_path, "A")
    assert result.totals_by_day == (7, 7, 7, 5, 7, 3, 4)
    assert (result.weekday, result.weekend_days) == (3, (6,))
    assert (result.score.weekday, result.score.weekend) == (5, 4)


def test_the_day_is_chosen_for_the_whole_site(tmp_path):
    """Not each route's own worst day, which would be a day that never happens."""
    b = Builder({"MON": "1000000", "TWTF": "0111100", **WEEK})
    b.every("1", "MON", "A", 1)
    b.every("1", "TWTF", "A", 5)
    b.every("2", "MON", "A", 6)
    b.every("2", "TWTF", "A", 3)
    result = b.count(tmp_path, "A")
    assert (result.weekday, result.score.weekday) == (0, 7)


# Distance limits and route variants


@pytest.mark.parametrize(("kind", "limit"), [("3", 0.25), ("1", 0.5), ("2", 0.5), ("4", 0.5)])
def test_distance_limit_by_mode(tmp_path, kind, limit):
    b = Builder()
    b.every("1", "WK", "A", 2, kind=kind)
    assert b.count(tmp_path / "at", ("A", limit)).routes
    beyond = b.count(tmp_path / "beyond", ("A", limit + 0.001))
    assert beyond.routes == []
    assert beyond.excluded[0].reason == f"farther than {limit} mi"


def sbs(b):
    b.every("M15", "WK", "A", 4)
    b.every("M15+", "WK", "B", 6)


def test_select_bus_is_an_ordinary_bus_sharing_one_stop_with_the_local(tmp_path):
    b = Builder()
    sbs(b)
    route = only(b.count(tmp_path / "merged", "A", "B"))
    assert (route.route, route.mode, route.by_day[0]) == ("M15", "bus", 6)
    apart = b.count(tmp_path / "apart", "A", "B", merge_sbs_with_local=False)
    assert apart.totals_by_day[0] == 10


def test_select_bus_as_brt_gets_the_longer_distance(tmp_path):
    b = Builder()
    sbs(b)
    stops = ("A", 0.4), ("B", 0.4)
    assert b.count(tmp_path / "bus", *stops).routes == []
    route = only(b.count(tmp_path / "brt", *stops, sbs_mode="brt"))
    assert (route.mode, route.by_day[0]) == ("brt", 6)


def test_express_variant_counts_with_its_local(tmp_path):
    b = Builder()
    b.every("6", "WK", "A", 3, kind="1")
    b.trip("6X", "WK", [("A", "12:00:00"), FAR], kind="1")
    route = only(b.count(tmp_path / "merged", "A"))
    assert (route.route, route.by_day[0]) == ("6", 4)
    assert len(b.count(tmp_path / "apart", "A", merge_express_variants=False).routes) == 2


def test_unknown_route_types_are_ignored(tmp_path):
    b = Builder()
    b.every("1", "WK", "A", 2)
    b.every("SHUTTLE", "WK", "A", 2, kind="711")
    assert only(b.count(tmp_path, "A")).route == "1"


@pytest.mark.parametrize("below", [True, False])
def test_threshold_through_the_whole_pipeline(tmp_path, below):
    b = Builder()
    b.every("1", "WK", "A", 71 if below else 72)
    b.every("1", "SA", "A", 30)
    assert b.count(tmp_path, "A").score.points == (0 if below else 1)
