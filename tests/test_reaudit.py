"""The second audit: entrances, other stop and direction choices, and judgment calls."""

import pytest
from fake_city import SECRET, build
from gtfs import Builder
from osm_grid import at
from test_audit import service, v4

from transit_points import evidence
from transit_points.choices import score_range
from transit_points.config import load_classifications, load_rules, load_settings


@pytest.fixture(scope="module")
def calculator(tmp_path_factory):
    return build(tmp_path_factory.mktemp("data"))


def run(calculator, version="v5", **options):
    return list(calculator.run(version, SECRET, **options))[-1]["result"]


def ranged(result):
    return score_range(result, load_rules(), load_settings())


def test_v5_weekend_uses_the_higher_day(tmp_path):
    b = Builder()
    service(b, 132, 78, 30)
    score = b.count(tmp_path, "A", version="v5").score
    assert (score.weekend, score.points) == (78, 2)


def test_v5_stops_at_four_points(tmp_path):
    b = Builder()
    service(b, 900, 900, 900)
    score = b.count(tmp_path, "A", version="v5").score
    assert (score.points, score.max_points) == (4, 4)


@pytest.mark.parametrize(("first", "second", "bonus"), [(50, 50, 1), (60, 40, 1), (61, 39, 0)])
def test_v4_extra_point_at_the_share_limit(first, second, bonus):
    assert v4(("bus", first, first), ("bus", second, second)).bonus_points == bonus


# Several entrances


def test_a_stop_can_be_reached_from_any_entrance(calculator):
    """B2 is 500 m from the address and 300 m from a second entrance."""
    one = run(calculator)
    two = run(calculator, more_entrances=[at(12, 10)])
    assert {r["route"] for r in one["routes"]} == {"B1", "6"}
    routes = {r["route"]: r for r in two["routes"]}
    assert len(two["routes"]) == len(routes) == 3  # each route once
    assert routes["B2"]["entrance"] == 2
    assert routes["B2"]["walk_mi"] == pytest.approx(300 / 1609.344, abs=0.001)
    assert two["score"]["weekday_trips"] == 240
    assert len(two["site"]["entrances"]) == 2
    assert two["areas"][0]["shape"] != one["areas"][0]["shape"]


def test_a_second_entrance_never_lengthens_a_walk(calculator):
    one = {r["route"]: r for r in run(calculator)["routes"]}
    two = {r["route"]: r for r in run(calculator, more_entrances=[at(9, 10)])["routes"]}
    for route, r in one.items():
        assert (two[route]["walk_mi"], two[route]["entrance"]) == (r["walk_mi"], 1)


def test_confirmation_covers_every_entrance(calculator):
    result = run(calculator, more_entrances=[at(12, 10)], entrance_confirmed=True)
    assert any("they are functional entrances" in a for a in result["assumptions"])
    assert any(c["done"] and "entrances confirmed" in c["text"] for c in result["checklist"])


# Other stops and directions


def two_routes(b, high=200, low=100, other=100):
    """Route 1 is busier one way. Weekend trips are 60% of weekday trips."""
    for service_id, share in (("WK", 1), ("SA", 0.6), ("SU", 0.6)):
        b.every("1", service_id, "A", int(high * share), "0")
        b.every("1", service_id, "A", int(low * share), "1")
        for direction in "01":
            b.every("2", service_id, "A", int(other * share), direction)


@pytest.mark.parametrize(("choice", "weekday", "points"), [("lower", 200, 4), ("higher", 300, 3)])
def test_v4_fewer_trips_can_score_more(tmp_path, choice, weekday, points):
    """The auditor's example. The trips and the extra point have to be scored together."""
    b = Builder()
    two_routes(b)
    result = b.count(tmp_path, "A", version="v4", direction_choice=choice)
    assert (result.score.weekday, result.score.points) == (weekday, points)
    found = ranged(result)
    low, best = found.lowest.tally.score, found.best.tally.score
    assert found.every_combination
    assert (low.weekday, low.points, low.bonus_points) == (300, 3, 0)
    assert (best.weekday, best.points, best.bonus_points) == (200, 4, 1)
    changed = found.lowest if choice == "lower" else found.best
    assert [r.route for r, _ in changed.changes] == ["1"]
    assert "from 3 to 4 points" in evidence.score_choices(result, found)["summary"]


def test_v5_same_choices_do_not_change_the_score(tmp_path):
    b = Builder()
    two_routes(b)
    found = ranged(b.count(tmp_path, "A", version="v5"))
    assert found.lowest.tally.score.points == found.best.tally.score.points == 3
    assert found.lowest.changes == found.best.changes == []


def test_another_stop_of_the_same_route_is_tried(tmp_path):
    b = Builder()
    for service_id, near, far in (("WK", 40, 80), ("SA", 20, 40), ("SU", 20, 40)):
        b.every("1", service_id, "near", near)
        b.every("1", service_id, "far", far)
    result = b.count(tmp_path, ("near", 0.1), ("far", 0.2), version="v5")
    found = ranged(result)
    assert (result.score.points, found.best.tally.score.points) == (0, 1)
    assert [(r.route, c.stop_name) for r, c in found.best.changes] == [("1", "Stop far")]


def test_many_routes_are_searched_without_trying_everything(tmp_path):
    b = Builder()
    for route in range(14):
        for service_id in ("WK", "SA", "SU"):
            b.every(str(route), service_id, "A", 2 + route % 3, "0")
            b.every(str(route), service_id, "A", 10, "1")
    result = b.count(tmp_path, "A", version="v5")
    found = ranged(result)
    assert not found.every_combination
    assert (result.score.weekday, result.score.points) == (41, 0)
    # All 14 the busy way is 140, enough for 132 / 78. The best found must reach it.
    assert found.best.tally.score.points == 2


# Judgment calls and completeness


def test_a_score_that_depends_on_a_classification_says_so(tmp_path):
    b = Builder()
    for service_id in ("WK", "SA", "SU"):
        b.every("M1+", service_id, "A", 80)
    stop = ("A", 0.4)
    now = b.count(tmp_path / "a", stop)
    other = b.count(tmp_path / "b", stop, sbs_mode="brt")
    item = next(c for c in load_classifications() if c.setting == "sbs_mode")
    note = evidence.classification(item, now, other)
    assert note["changes_points"]
    assert "would be 1 instead of 0" in note["text"]
    assert evidence.classification(item, now, now) is None


def test_every_classification_is_a_real_setting():
    settings = load_settings()
    for c in load_classifications():
        assert getattr(settings, c.setting).value != c.alternative
        settings.with_values(**{c.setting: c.alternative})


def test_no_known_gaps_is_not_called_complete(calculator, monkeypatch):
    monkeypatch.setattr(calculator, "feeds", calculator.feeds.model_copy(update={"not_loaded": []}))
    result = run(calculator)
    assert result["completeness"]["status"] == "no_known_gaps"
    assert "not proof" in result["completeness"]["summary"]
    inventory = next(c for c in result["checklist"] if "nearby transit checked" in c["text"])
    assert not inventory["done"]
    assert any("addenda" in c["text"] and not c["done"] for c in result["checklist"])


def test_schedule_files_can_be_traced(calculator):
    feed = run(calculator)["data"][0]
    assert feed["url"].startswith("https://")
    assert feed["sha256"] == "a" * 64
