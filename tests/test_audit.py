"""The cases the December 2026 compliance audit asked for, with answers worked out by hand."""

import pytest
from fake_city import SECRET, build
from gtfs import Builder
from osm_grid import at

from transit_points.config import Circle, load_rules, load_settings
from transit_points.counter import NearbyStop, count
from transit_points.geo import MILE_M, haversine_m
from transit_points.scoring import RouteTrips, score
from transit_points.service import weekend_note


@pytest.fixture(scope="module")
def calculator(tmp_path_factory):
    return build(tmp_path_factory.mktemp("data"))


def run(calculator, version="v5", **options):
    return list(calculator.run(version, SECRET, **options))[-1]["result"]


def service(b, weekday, saturday, sunday, route="1"):
    """The same trips in both directions, because v4 needs a route to run both ways."""
    for service_id, trips in (("WK", weekday), ("SA", saturday), ("SU", sunday)):
        for direction in "01":
            b.every(route, service_id, "A", trips, direction)


# Weekend trips


@pytest.mark.parametrize(
    ("version", "weekend", "points"), [("v4", 35, 0), ("v4.1", 50, 1), ("v5", 50, 1)]
)
def test_72_weekday_50_saturday_20_sunday(tmp_path, version, weekend, points):
    b = Builder()
    service(b, 72, 50, 20)
    result = b.count(tmp_path, "A", version=version)
    assert (result.score.weekday, result.score.weekend) == (72, weekend)
    assert result.score.points == points


@pytest.mark.parametrize(("saturday", "sunday", "weekend", "points"), [
    (50, 29, 39.5, 0), (50, 30, 40, 1), (51, 30, 40.5, 1),
])  # fmt: skip
def test_v4_average_is_never_rounded_up(tmp_path, saturday, sunday, weekend, points):
    b = Builder()
    service(b, 72, saturday, sunday)
    result = b.count(tmp_path, "A", version="v4").score
    assert (result.weekend, result.points) == (weekend, points)


def test_v4_averages_a_day_with_no_trips_as_zero_unless_configured(tmp_path):
    b = Builder()
    service(b, 72, 80, 0)
    result = b.count(tmp_path / "a", "A", version="v4")
    assert (result.score.weekend, result.score.points) == (40, 1)
    assert "one day has no trips" in weekend_note(result)
    strict = b.count(tmp_path / "b", "A", version="v4", average_weekend_needs_both_days=True)
    assert (strict.score.weekend, strict.score.points) == (0, 0)


def test_two_half_trips_make_a_whole_number():
    total = v4(("bus", 80, 30.5), ("bus", 80, 30.5)).weekend
    assert (total, type(total)) == (61, int)


# The v4 extra point


def v4(*routes):
    trips = [RouteTrips(*r) for r in routes]
    return score(trips, "v4", load_rules(), load_settings())


def test_extra_point_uses_shares_of_documented_trips():
    """60 and 40 of 100 weekday trips, 36 and 24 of 60 weekend trips."""
    result = v4(("bus", 60, 36), ("bus", 40, 24))
    assert (result.base_points, result.bonus_points) == (1, 1)
    assert (result.diversity.weekday_share, result.diversity.weekend_share) == (0.6, 0.6)


def test_weekday_and_weekend_shares_are_checked_separately():
    assert v4(("bus", 50, 40), ("bus", 50, 20)).bonus_points == 0
    assert v4(("bus", 70, 30), ("bus", 30, 30)).bonus_points == 0


def test_commuter_only_site_can_reach_four_points():
    result = v4(("commuter_rail", 30, 6), ("commuter_rail", 30, 6))
    assert (result.base_points, result.bonus_points, result.points) == (3, 1, 4)


# Coverage, distance and entrance


def test_missing_path_feed_near_a_path_station_is_incomplete(calculator):
    lat, lon = at(12, 10)
    path = calculator.feeds.feeds["mta_subway"].model_copy(
        update={
            "agency": "PATH",
            "near": [Circle(place="33rd Street", lat=lat, lon=lon, miles=0.5)],
        }
    )
    was, unrelated = calculator.feeds, []
    try:
        calculator.feeds = was.model_copy(update={"not_loaded": unrelated})
        assert run(calculator)["completeness"]["status"] == "coverage_not_verified"
        calculator.feeds = was.model_copy(
            update={"feeds": was.feeds | {"path": path}, "not_loaded": unrelated}
        )
        found = run(calculator)["completeness"]
    finally:
        calculator.feeds = was
    assert found["status"] == "known_missing_service"
    assert (
        "PATH (near 33rd Street)" in found["summary"] and "not a final answer" in found["summary"]
    )


def test_rail_entrance_just_past_half_a_mile_on_foot_is_excluded(calculator):
    """5 blocks east and 3.208 north is 0.51 mi on foot but 0.37 mi in a straight line."""
    site, entrance = at(10, 10), at(15, 13.208)
    network = calculator.data().network
    _, (walk,) = network.measure(site, [entrance], MILE_M, 150)
    miles = walk.distance_m / MILE_M
    assert miles == pytest.approx(0.51, abs=0.001)
    assert haversine_m(*site, *entrance) / MILE_M < 0.5
    result = count(
        [NearbyStop("mta_subway", "station", miles)],
        calculator.data().folders,
        calculator.feeds.feeds,
        "v5",
        calculator.rules,
        calculator.settings,
    )
    assert result.routes == []
    assert result.excluded[0].reason == "farther than 0.5 mi"


def test_entrance_confirmation_is_part_of_the_result(calculator):
    for confirmed in (False, True):
        r = run(calculator, entrance_confirmed=confirmed)
        assert r["site"]["entrance_confirmed"] is confirmed
        (item,) = [c for c in r["checklist"] if "Functional entrance" in c["text"]]
        assert item["done"] is confirmed


# Evidence


def test_ledger_adds_up_to_the_totals(calculator):
    for version in ("v4.1", "v5"):
        r = run(calculator, version)
        for day, total in r["trips_by_day"].items():
            assert sum(x["by_day"][day] for x in r["routes"]) == total
        assert sum(x["share"]["weekday"] for x in r["routes"]) == pytest.approx(1, abs=0.001)


def test_v5_says_the_credit_is_worth_more_than_this_path(calculator):
    r = run(calculator)
    assert r["score"]["max_points"] == 4
    assert "up to 4 points" in r["scope"] and "up to 6 points" in r["scope"]


def test_every_version_names_its_sources(calculator):
    for version in ("v4", "v4.1", "v5"):
        r = run(calculator, version)
        assert r["rules"]["references"] and r["not_evaluated"]
        assert any("project-sponsored" in t.lower() for t in r["not_evaluated"])
