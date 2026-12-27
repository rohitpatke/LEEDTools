"""The third audit: data terms, completeness, the v4 zero-day reading and what the PDF claims."""

import copy
import shutil
from datetime import date

import pytest
from fake_city import SECRET, build, schedule
from gtfs import FEED, MONDAY, Builder
from osm_grid import at
from pydantic import ValidationError
from test_audit import service
from test_report import read, squash

from transit_points import cli, evidence
from transit_points.config import Circle, load_feeds, load_rules
from transit_points.download import Download
from transit_points.permissions import Permissions, load_permissions
from transit_points.report import Renderer
from transit_points.schedule import slots
from transit_points.store import Store


@pytest.fixture(scope="module")
def calculator(tmp_path_factory):
    return build(tmp_path_factory.mktemp("data"))


@pytest.fixture
def no_gaps(calculator, monkeypatch):
    """The made-up city with nothing known to be missing."""
    monkeypatch.setattr(calculator, "feeds", calculator.feeds.model_copy(update={"not_loaded": []}))
    return calculator


def run(calculator, version="v5", **options):
    return list(calculator.run(version, SECRET, **options))[-1]["result"]


def with_terms(**changes):
    return FEED.model_copy(update={"terms": FEED.terms.model_copy(update=changes)})


ACCEPTED = {
    "version": "1",
    "accepted_on": date(2027, 1, 5),
    "accepted_by": "A Person",
    "permitted_use": "Education",
}


# Data terms


def test_every_feed_has_reviewed_terms():
    for feed_id, feed in load_feeds().feeds.items():
        assert feed.terms.reviewed, feed_id
        assert feed.terms.url or feed.terms.acceptance == "none_found", feed_id
    assert load_feeds().feeds["nice"].terms.commercial_use == "restricted"


def test_a_feed_without_terms_is_not_valid():
    data = FEED.model_dump(exclude={"terms"})
    with pytest.raises(ValidationError, match="terms"):
        type(FEED).model_validate(data)


@pytest.mark.parametrize(("feed", "permissions", "why"), [
    (FEED, Permissions(), None),
    (FEED, Permissions(turned_off=["x"]), "turned off"),
    (with_terms(reviewed=None), Permissions(), "not been reviewed"),
    (with_terms(acceptance="operator", version="1"), Permissions(), "has not accepted"),
    (with_terms(acceptance="operator", version="1"),
     Permissions(accepted={"x": ACCEPTED}), None),
    (with_terms(acceptance="operator", version="2"),
     Permissions(accepted={"x": ACCEPTED}), "changed"),
    (with_terms(reviewed=None, acceptance="operator", version="1"),
     Permissions(accepted={"x": ACCEPTED}), "not been reviewed"),
])  # fmt: skip
def test_who_may_use_a_feed(tmp_path, feed, permissions, why):
    store = Store(tmp_path, load_feeds().model_copy(update={"feeds": {"x": feed}}), permissions)
    fetched = []

    def fetch(feed, target):
        fetched.append(feed)
        shutil.copy(schedule().zip(tmp_path / "source.zip"), target)
        return Download("b" * 64, None)

    attempt = store.update("x", MONDAY, fetch)
    if why is None:
        assert attempt["ok"] and store.loaded()
    else:
        assert why in attempt["error"] and attempt["refused"]
        assert not fetched and not store.loaded()


def test_a_copy_on_disk_is_not_used_once_its_feed_is_off(tmp_path):
    feeds = load_feeds().model_copy(update={"feeds": {"x": FEED}})
    source = schedule().zip(tmp_path / "source.zip")

    def fetch(feed, target):
        shutil.copy(source, target)
        return Download("b" * 64, None)

    assert Store(tmp_path, feeds, Permissions()).update("x", MONDAY, fetch)["ok"]
    off = Store(tmp_path, feeds, Permissions(turned_off=["x"]))
    assert not off.loaded()
    assert any("turned off" in w for w in off.warnings(MONDAY))


def test_feeds_that_are_off_are_not_scheduled_or_downloaded(tmp_path, monkeypatch, capsys):
    path = tmp_path / "terms.yaml"
    path.write_text("turned_off: [nice]")
    monkeypatch.setenv("TERMS_FILE", str(path))
    assert "nice" not in slots(tmp_path, load_feeds())
    assert "path" in slots(tmp_path, load_feeds())
    assert cli.main(["--data", str(tmp_path), "update", "--only", "nice"]) == 0
    assert "nice: skipped, turned off" in capsys.readouterr().out
    assert cli.main(["--data", str(tmp_path), "terms"]) == 0
    out = capsys.readouterr().out
    assert "nice: OFF" in out and "NJ Transit bus and rail: not loaded" in out


@pytest.mark.parametrize(
    "text", ["turned_of: [nice]", "accepted: {nice: {version: '1'}}", "- nice"]
)
def test_a_bad_terms_file_stops_the_app(tmp_path, text):
    path = tmp_path / "terms.yaml"
    path.write_text(text)
    with pytest.raises(ValidationError):
        load_permissions(path)


def test_the_example_terms_file_is_valid():
    path = load_permissions.__globals__["TERMS_FILE"].with_name("terms.example.yaml")
    assert load_permissions(path) == Permissions()


# Completeness


def status(point, **options):
    rules, feeds = load_rules(), load_feeds()
    options = {"loaded": feeds.feeds, "refused": {}, "checked": False} | options
    return evidence.completeness(
        [point],
        feeds,
        options["loaded"],
        options["refused"],
        options["checked"],
        options["result"],
        rules.versions["v5"],
    )


@pytest.fixture(scope="module")
def counted(tmp_path_factory):
    b = Builder()
    service(b, 80, 80, 80)
    return b.count(tmp_path_factory.mktemp("counted"), "A")


BELLEROSE, PENN, HARLEM = (40.7330, -73.7180), (40.7503, -73.9929), (40.8116, -73.9465)


def test_nice_turned_off_makes_eastern_queens_incomplete(counted):
    loaded = {f for f in load_feeds().feeds if f != "nice"}
    options = {"loaded": loaded, "refused": {"nice": "turned off"}, "result": counted}
    found = status(BELLEROSE, **options)
    assert found["status"] == "known_missing_service"
    assert "NICE" in found["summary"] and "eastern Queens" in found["summary"]
    assert next(m for m in found["missing"] if "NICE" in m["name"])["why"] == "turned off"
    # NICE does not run in Harlem, so nothing is known to be missing there.
    assert status(HARLEM, **options)["status"] == "coverage_not_verified"


def test_nj_transit_near_penn_station_is_never_complete(counted):
    found = status(PENN, checked=True, result=counted)
    assert found["status"] == "known_missing_service"
    assert "NJ Transit" in found["summary"]


def test_complete_needs_a_person(no_gaps):
    plain, checked = run(no_gaps), run(no_gaps, coverage_checked=True)
    assert plain["completeness"]["status"] == "coverage_not_verified"
    assert checked["completeness"]["status"] == "verified_complete"
    assert "cannot check that itself" in checked["completeness"]["summary"]

    def done(result):
        return next(c["done"] for c in result["checklist"] if "local transit maps" in c["text"])

    assert (done(plain), done(checked)) == (False, True)


def test_a_missing_service_outranks_the_persons_check(calculator, monkeypatch):
    lat, lon = at(10, 10)
    other = (
        load_feeds()
        .not_loaded[0]
        .model_copy(update={"near": [Circle(place="here", lat=lat, lon=lon, miles=0.5)]})
    )
    monkeypatch.setattr(
        calculator, "feeds", calculator.feeds.model_copy(update={"not_loaded": [other]})
    )
    result = run(calculator, coverage_checked=True)
    assert result["completeness"]["status"] == "known_missing_service"
    assert any(not c["done"] and "by hand" in c["text"] for c in result["checklist"])


# LEED v4 with no trips on one weekend day


def zero_day(tmp_path, version, *trips):
    b = Builder()
    service(b, *trips)
    now = b.count(tmp_path / "now", "A", version=version)
    strict = b.count(
        tmp_path / "strict", "A", version=version, average_weekend_needs_both_days=True
    )
    return now, evidence.zero_day(now, strict)


def test_v4_zero_sunday_that_decides_the_points(tmp_path):
    now, note = zero_day(tmp_path, "v4", 72, 80, 0)
    assert (now.score.weekend, now.score.points) == (40, 1)
    assert (note["changes_points"], note["published_points"], note["stricter_points"]) == (
        True,
        1,
        0,
    )
    assert "not a BD+C requirement" in note["text"] and "GBCI" in note["text"]


def test_v4_zero_saturday_that_changes_nothing(tmp_path):
    now, note = zero_day(tmp_path, "v4", 71, 0, 80)
    assert now.score.points == 0
    assert not note["changes_points"]
    assert "no Saturday trips" in note["text"] and "same either way" in note["text"]


@pytest.mark.parametrize(("version", "trips"), [
    ("v4", (72, 50, 20)), ("v4", (72, 0, 0)), ("v4.1", (72, 80, 0)), ("v5", (72, 80, 0)),
])  # fmt: skip
def test_no_warning_where_the_readings_agree(tmp_path, version, trips):
    assert zero_day(tmp_path, version, *trips)[1] is None


def test_v4_1_two_points_at_the_threshold(tmp_path):
    b = Builder()
    service(b, 100, 70, 30)
    score = b.count(tmp_path, "A", version="v4.1").score
    assert (score.weekend, score.points) == (70, 2)


def test_the_zero_day_reading_reaches_the_report(tmp_path):
    b = Builder()
    lat, lon = at(12, 10)
    for service_id, trips in (("WK", 72), ("SA", 80)):
        for direction in "01":
            b.every("1", service_id, "A", trips, direction)
    b.stops["A"] |= {"stop_lat": f"{lat:.7f}", "stop_lon": f"{lon:.7f}"}
    result = run(build(tmp_path, b.zip(tmp_path / "zero.zip")), "v4")
    assert (result["score"]["points"], result["zero_day"]["stricter_points"]) == (1, 0)
    assert any("GBCI" in c["text"] and not c["done"] for c in result["checklist"])
    pages = "".join(squash(p) for p in read(Renderer().render(result, None)))
    assert squash("Score depends on an interpretation.") in pages
    assert squash("not a BD+C requirement") in pages


# What the result claims


@pytest.mark.parametrize("version", ["v4", "v4.1", "v5"])
def test_no_answer_makes_a_result_verified(no_gaps, version):
    result = run(no_gaps, version, entrance_confirmed=True, coverage_checked=True)
    still = [c for c in result["checklist"] if not c["done"]]
    assert len(still) >= 3
    assert result["standing"].startswith("Preliminary estimate, not LEED-verified.")
    assert f"{len(still)} of {len(result['checklist'])} checks" in result["standing"]
    pages = read(Renderer().render(result, None))
    assert "not LEED-verified" in pages[1]
    assert all("Not for commercial use" in p for p in pages)


def test_v4_scope_is_existing_scheduled_service(calculator):
    scope = run(calculator, "v4")["scope"]
    assert scope.startswith("Existing scheduled public-transit service estimate under LEED v4 BD+C")
    assert "whole credit" not in scope


def test_a_partial_search_is_never_called_the_highest(calculator):
    result = run(calculator)
    assert result["choices"]["every_combination"]
    partial = copy.deepcopy(result)
    change = {
        "agency": "X",
        "route": "9",
        "mode": "bus",
        "stop": "Y",
        "direction": "Z",
        "walk_mi": 0.1,
    }
    partial["choices"] |= {
        "every_combination": False,
        "summary": "The search found more.",
        "best": partial["choices"]["best"] | {"points": 3, "changes": [change]},
    }
    text = "".join(squash(p) for p in read(Renderer().render(partial, None)))
    assert squash("Highest score the search found: 3 points") in text
    partial["choices"]["every_combination"] = True
    text = "".join(squash(p) for p in read(Renderer().render(partial, None)))
    assert squash("Highest score: 3 points") in text


def test_a_result_keeps_the_files_it_was_made_from(tmp_path):
    calc = build(tmp_path)
    before = run(calc)
    b = Builder()
    b.every("NEW", "WK", "near", 10)
    b.every("NEW", "SA", "near", 10)
    b.every("NEW", "SU", "near", 10)
    b.stops["near"] |= dict(zip(("stop_lat", "stop_lon"), map(str, at(12, 10)), strict=True))
    source = b.zip(tmp_path / "new.zip")

    def fetch(feed, target):
        shutil.copy(source, target)
        return Download("c" * 64, None)

    calc.feed_store.feeds = calc.feeds.model_copy(
        update={
            "limits": calc.feeds.limits.model_copy(update={"min_trips_vs_last_good": 0.0}),
        }
    )
    assert calc.feed_store.update("mta_subway", MONDAY, fetch)["ok"]
    after = run(calc)
    stored = calc.results.get(before["result_id"])
    assert stored["data"][0]["sha256"] == "a" * 64
    assert after["data"][0]["sha256"] == "c" * 64
    assert "a" * 64 in "".join(squash(p) for p in read(Renderer().render(stored, None)))


def test_terms_travel_with_each_file(calculator):
    terms = run(calculator)["data"][0]["terms"]
    assert terms["url"].startswith("https://www.mta.info/")
    assert terms["reviewed"] == "2026-12-27"
