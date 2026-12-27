"""Proves that data terms are enforced by the running app, with a copy of the feed already on disk.

The made-up city gets a second feed, "Other Transit", with one route, X9. Each case asks the real
API for a result and a PDF, and checks what the updater would download.
"""

import copy
import json
import shutil
from datetime import date

import pytest
import yaml
from fake_city import SECRET, build
from fastapi.testclient import TestClient
from gtfs import MONDAY, Builder
from osm_grid import at
from pydantic import ValidationError
from test_report import read, squash

from transit_points import cli, config, permissions, schedule, store
from transit_points.api import create_app
from transit_points.download import Download
from transit_points.service import Calculator

TODAY = date(2027, 3, 1)
RECORD = {
    "version": "2026-01",
    "accepted_on": "2027-01-05",
    "accepted_by": "A Person",
    "permitted_use": "Education",
}


@pytest.fixture(scope="module")
def city(tmp_path_factory):
    """A data folder in which both feeds were downloaded while that was allowed."""
    root = tmp_path_factory.mktemp("city")
    calc = build(root)
    b = Builder()
    lat, lon = at(12, 10)
    for service_id in ("WK", "SA", "SU"):
        b.every("X9", service_id, "shared", 40)
    b.stops["shared"] |= {"stop_lat": f"{lat:.7f}", "stop_lon": f"{lon:.7f}"}
    source = b.zip(root / "other.zip")
    other = calc.feeds.feeds["mta_subway"].model_copy(update={"agency": "Other Transit"})
    feeds = calc.feeds.model_copy(update={"feeds": calc.feeds.feeds | {"other": other}})

    def fetch(feed, target):
        shutil.copy(source, target)
        return Download("d" * 64, None)

    assert store.Store(root / "feeds", feeds).update("other", MONDAY, fetch)["ok"]
    return root, feeds, calc.geocoder


@pytest.fixture
def start(city, tmp_path, monkeypatch):
    """Starts the app as a server would, from the files on disk."""
    root, feeds, geocoder = city
    monkeypatch.setattr(permissions, "today", lambda: TODAY)

    def go(terms: dict, private: dict | None = None):
        path = tmp_path / "terms.yaml"
        path.write_text(yaml.safe_dump(private or {}))
        monkeypatch.setenv("TERMS_FILE", str(path))
        other = feeds.feeds["other"]
        other = other.model_copy(update={"terms": other.terms.model_copy(update=terms)})
        changed = feeds.model_copy(update={"feeds": feeds.feeds | {"other": other}})
        for module in ("service", "cli"):
            monkeypatch.setattr(f"transit_points.{module}.load_feeds", lambda: changed)
        calc = Calculator(root, geocoder)
        limits = dict.fromkeys(("suggest", "calculate", "report"), 1000)
        return changed, TestClient(create_app(calc, limits))

    return go


def ask(client) -> tuple[dict, str]:
    lines = client.post("/api/calculate", json={"version": "v5", "address": SECRET}).text
    result = json.loads(lines.splitlines()[-1])["result"]
    pdf = client.post("/api/report", json={"result_id": result["result_id"]})
    assert pdf.status_code == 200
    return result, "".join(squash(page) for page in read(pdf.content))


NEEDS_ACCEPTANCE = {"acceptance": "operator", "version": "2026-01"}
REFUSED = {
    "terms never reviewed": ({"reviewed": None}, None, "not been reviewed"),
    "acceptance missing": (NEEDS_ACCEPTANCE, None, "has not accepted"),
    "acceptance of older terms": (
        NEEDS_ACCEPTANCE | {"version": "2027-01"},
        {"accepted": {"other": RECORD}},
        "have to be accepted again",
    ),
    "acceptance expired yesterday": (
        NEEDS_ACCEPTANCE,
        {"accepted": {"other": RECORD | {"expires_on": "2027-02-28"}}},
        "ended on 2027-02-28",
    ),
    "permission expired for a feed without terms": (
        {"acceptance": "none_found", "version": "2026-01"},
        {"accepted": {"other": RECORD | {"expires_on": "2027-02-28"}}},
        "ended on 2027-02-28",
    ),
    "turned off": ({}, {"turned_off": ["other"]}, "turned off"),
}
ALLOWED = {
    "accepted by download": ({}, None),
    "acceptance recorded": (NEEDS_ACCEPTANCE, {"accepted": {"other": RECORD}}),
    "acceptance ends today": (
        NEEDS_ACCEPTANCE,
        {"accepted": {"other": RECORD | {"expires_on": "2027-03-01"}}},
    ),
}


@pytest.mark.parametrize(("terms", "private", "why"), REFUSED.values(), ids=REFUSED)
def test_a_cached_feed_is_not_used_shown_or_downloaded(
    start, city, monkeypatch, capsys, terms, private, why
):
    feeds, client = start(terms, private)
    assert (city[0] / "feeds" / "other" / "current.json").exists()  # the old copy is there

    result, pdf = ask(client)
    assert "X9" not in {r["route"] for r in result["routes"] + result["excluded"]}
    assert result["score"]["weekday_trips"] == 160
    assert "Other Transit" not in {d["name"] for d in result["data"]}
    assert result["completeness"]["status"] == "known_missing_service"
    assert any("Other Transit" in w and why in w for w in result["warnings"])
    assert "X9" not in pdf and "d" * 64 not in pdf
    assert squash("Not loaded, so not counted: Other Transit") in pdf

    def no_network(*_):
        raise AssertionError("tried to download")

    monkeypatch.setattr(store, "download", no_network)
    assert cli.main(["--data", str(city[0]), "update", "--only", "other"]) == 0
    out = capsys.readouterr().out
    assert "other: skipped" in out and why in out
    assert "other" not in schedule.slots(city[0], feeds)


@pytest.mark.parametrize(("terms", "private"), ALLOWED.values(), ids=ALLOWED)
def test_an_allowed_feed_is_used_and_kept_up_to_date(
    start, city, monkeypatch, capsys, terms, private
):
    """The same checks the other way round, so the tests above cannot pass by accident."""
    feeds, client = start(terms, private)
    result, pdf = ask(client)
    assert "X9" in {r["route"] for r in result["routes"]}
    assert result["score"]["weekday_trips"] == 200
    assert "X9" in pdf and "d" * 64 in pdf
    assert "other" in schedule.slots(city[0], feeds)

    tried = []

    def network(url, *_):
        tried.append(url)
        raise OSError("no network in tests")

    monkeypatch.setattr(store, "download", network)
    assert cli.main(["--data", str(city[0]), "update", "--only", "other"]) == 1
    assert tried == [feeds.feeds["other"].url]


def test_a_permission_that_ends_while_the_app_runs(start, monkeypatch):
    private = {"accepted": {"other": RECORD | {"expires_on": "2027-03-01"}}}
    _, client = start(NEEDS_ACCEPTANCE, private)
    assert "X9" in {r["route"] for r in ask(client)[0]["routes"]}
    monkeypatch.setattr(permissions, "today", lambda: date(2027, 3, 2))
    assert "X9" not in {r["route"] for r in ask(client)[0]["routes"]}


def test_the_app_has_no_data_when_every_feed_is_off(start):
    _, client = start({}, {"turned_off": ["mta_subway", "other"]})
    response = client.get("/api/health")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "data_unavailable"


def test_a_feed_with_no_terms_entry_stops_the_app(city, monkeypatch):
    whole = config._read("feeds.yaml")
    broken = copy.deepcopy(whole)
    del broken["feeds"]["path"]["terms"]
    monkeypatch.setattr(config, "_read", lambda name: broken)
    config.load_feeds.cache_clear()
    try:
        with pytest.raises(ValidationError, match=r"feeds\.path\.terms"):
            create_app(Calculator(city[0], city[2]))
    finally:
        config.load_feeds.cache_clear()


def test_a_feed_without_published_terms_is_marked_until_permission_is_recorded(start):
    none = {"acceptance": "none_found", "version": "2026-01"}
    mark = "Permission not confirmed"
    result, pdf = ask(start(none)[1])
    assert any(w.startswith(mark) and "Other Transit" in w for w in result["warnings"])
    assert squash(mark) in pdf
    result, pdf = ask(start(none, {"accepted": {"other": RECORD}})[1])
    assert not any(w.startswith(mark) for w in result["warnings"])
    assert squash(mark) not in pdf


def test_which_real_feeds_are_not_confirmed():
    feeds = config.load_feeds().feeds
    none = permissions.Permissions()
    unconfirmed = {f for f, feed in feeds.items() if none.unconfirmed(f, feed)}
    assert unconfirmed == {"path", "ny_waterway", "roosevelt_island"}
