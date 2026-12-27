"""The API end to end: a made-up street grid and transit feed, and a fake address search."""

import json
import logging
import shutil
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient
from gtfs import MONDAY, Builder
from osm_grid import at, write_grid

from transit_points import service
from transit_points.api import RateLimiter, client_key, create_app
from transit_points.config import load_places
from transit_points.download import Download
from transit_points.entrances import InvalidEntrances, build_entrances
from transit_points.geocode import Geocoder, normalize
from transit_points.service import Calculator, ResultStore

SECRET = "10 TEST STREET"  # noqa: S105


def feature(n, name, point, borough="Manhattan", postcode="10001", **extra):
    return {
        "geometry": {"coordinates": [point[1], point[0]]},
        "properties": {
            "gid": f"nycpad:venue:{n}",
            "name": name,
            "borough": borough,
            "postalcode": postcode,
            **extra,
        },
    }


ADDRESSES = [
    feature(1, "10 TEST STREET", at(10, 10)),
    feature(2, "20 TWIN STREET", at(12, 10)),
    feature(3, "20 TWIN STREET", at(20, 20), "Brooklyn", "11201"),
    feature(4, "99 REMOTE STREET", at(30, 30)),
    feature(5, "1 WATER STREET", at(-4, 10)),
    feature(6, "5 JERSEY STREET", (40.75, -74.2)),
    feature(7, "20 B'WAY", at(12, 10)),
    feature(8, "20 BROADWAY", at(12, 10)),
    feature(9, "BIG TOWER", at(10, 10), match_type="exact"),
]


def address_search(request):
    """Like the real one, search returns other buildings when nothing matches."""
    params = dict(request.url.params)
    if request.url.path.endswith("/place"):
        return httpx.Response(
            200,
            json={"features": [f for f in ADDRESSES if f["properties"]["gid"] == params["ids"]]},
        )
    text = params["text"]
    if text == "down":
        return httpx.Response(500)
    if text == "slow":
        raise httpx.ReadTimeout("slow")
    if text == "garbage":
        return httpx.Response(200, content=b"<html>")
    parts = [p.strip() for p in text.split(",")]
    parsed = {}
    if parts[0][0].isdigit():
        parsed["housenumber"], parsed["street"] = parts[0].split(" ", 1)
    if len(parts) > 1:
        parsed["region" if len(parts[1]) == 2 else "locality"] = parts[1]
    return httpx.Response(
        200, json={"geocoding": {"query": {"parsed_text": parsed}}, "features": ADDRESSES}
    )


@pytest.fixture(scope="module")
def calculator(tmp_path_factory):
    root = tmp_path_factory.mktemp("data")
    calc = Calculator(root, Geocoder(load_places(), httpx.MockTransport(address_search)))

    b = Builder()
    for n, (lat, lon) in {
        "near": at(12, 10),
        "far_bus": at(15, 10),
        "station": at(16, 10),
        "end0": at(35, 35),
    }.items():
        b.stop(n)
        b.stops[n] |= {"stop_lat": f"{lat:.7f}", "stop_lon": f"{lon:.7f}"}
    for service_id, trips in (("WK", 80), ("SA", 35), ("SU", 20)):
        b.every("B1", service_id, "near", trips)
        b.every("B2", service_id, "far_bus", trips)
        b.every("6", service_id, "station", trips, kind="1")
    source = b.zip(root / "feed.zip")

    def fetch(feed, target):
        shutil.copy(source, target)
        return Download("a" * 64, None)

    feed = calc.feeds.feeds["mta_subway"].model_copy(
        update={"route_types": {"1": "subway", "3": "bus"}}
    )
    calc.feeds = calc.feeds.model_copy(update={"feeds": {"mta_subway": feed}})
    calc.feed_store.feeds = calc.feeds
    assert calc.feed_store.update("mta_subway", MONDAY, fetch)["ok"]
    assert calc.place_store.update_walk(date(2026, 5, 4), write_grid(root / "grid.osm"))["ok"]
    return calc


@pytest.fixture
def client(calculator):
    return TestClient(create_app(calculator, {"suggest": 1000, "calculate": 1000}))


def calculate(client, **body):
    response = client.post("/api/calculate", json={"version": "v5"} | body)
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines()]


def result(client, **body):
    return calculate(client, **body)[-1]["result"]


def error(client, **body):
    return calculate(client, **body)[-1]["error"]


def test_steps_arrive_in_order_then_the_result(client):
    lines = calculate(client, address=SECRET)
    assert [line["step"] for line in lines[:-1]] == list(service.STEPS)
    assert "result" in lines[-1]


def test_score_uses_walking_distance(client):
    r = result(client, address=SECRET)
    # B1 is 200 m away and the 6 is 600 m. B2 is 500 m, over the bus limit of 0.25 mi (402 m).
    assert [
        (x["route"], x["walk_mi"], x["weekday_trips"], x["weekend_trips"]) for x in r["routes"]
    ] == [("B1", 0.124, 80, 35), ("6", 0.373, 80, 35)]
    assert [(x["route"], x["walk_mi"], x["reason"]) for x in r["excluded"]] == [
        ("B2", 0.311, "farther than 0.25 mi")
    ]
    assert (r["score"]["points"], r["score"]["weekday_trips"]) == (1, 160)
    assert r["score"]["next_tier"]["weekend_needed"] == 8


def test_result_carries_what_the_report_needs(client, calculator):
    r = result(client, address=SECRET)
    assert r["address"] == "10 Test Street, Manhattan, NY 10001"
    assert r["estimate_only"] is True
    assert len(r["routes"][0]["weekday_departures"]) == r["routes"][0]["weekday_trips"]
    assert r["routes"][0]["direction"] == "Stop end0"
    assert r["routes"][0]["path"][0] == [round(x, 6) for x in at(10, 10)]
    assert any("PATH" in w for w in r["warnings"])
    for setting in calculator.settings.model_dump().values():
        assert setting["why"] in r["assumptions"]
    assert {d["name"] for d in r["data"]} >= {"OpenStreetMap walking network"}
    assert calculator.results.get(r["result_id"])["score"] == r["score"]


def test_suggestion_can_be_used_by_id(client):
    found = client.post("/api/suggest", json={"text": "10 test"}).json()["suggestions"]
    assert found[0]["label"] == "10 Test Street, Manhattan, NY 10001"
    assert result(client, place_id=found[0]["place_id"])["score"]["points"] == 1


def test_spellings_of_one_address_are_one_suggestion(client):
    labels = [
        s["label"]
        for s in client.post("/api/suggest", json={"text": "20 bro"}).json()["suggestions"]
    ]
    assert labels.count("20 Broadway, Manhattan, NY 10001") == 1


def test_moving_the_pin_changes_the_walk(client):
    lat, lon = at(11, 10)
    r = result(client, address=SECRET, pin={"lat": lat, "lon": lon})
    assert r["routes"][0]["walk_mi"] == 0.062
    assert (r["site"]["pin_moved"], r["site"]["pin_moved_ft"]) == (True, 328)
    # B2 is now 400 m away, inside the limit.
    assert "B2" in {x["route"] for x in r["routes"]}


# Every error in the brief, with a next step


@pytest.mark.parametrize(("body", "code"), [
    ({"address": "77 NOWHERE STREET"}, "address_not_found"),
    ({"address": "20 TWIN STREET"}, "several_matches"),
    ({"address": "10 TEST STREET, NJ"}, "outside_nyc"),
    ({"address": "5 JERSEY STREET"}, "outside_nyc"),
    ({"address": "1 WATER STREET"}, "no_walking_path"),
    ({"address": "down"}, "address_search_down"),
    ({"address": "slow"}, "address_search_down"),
    ({"address": "garbage"}, "address_search_down"),
    ({"place_id": "nycpad:venue:999"}, "address_not_found"),
])  # fmt: skip
def test_errors(client, body, code):
    found = error(client, **body)
    assert found["code"] == code
    assert found["message"] and found["next_step"]


def test_several_matches_can_be_told_apart(client):
    matches = error(client, address="20 TWIN STREET")["matches"]
    assert [m["label"] for m in matches] == [
        "20 Twin Street, Manhattan, NY 10001",
        "20 Twin Street, Brooklyn, NY 11201",
    ]
    assert result(client, address="20 TWIN STREET, Brooklyn")["address"] == matches[1]["label"]


def test_pin_must_stay_near_the_address(client):
    lat, lon = at(20, 20)
    assert error(client, address=SECRET, pin={"lat": lat, "lon": lon})["code"] == "pin_too_far"


def test_no_qualifying_stops_is_a_zero_with_an_explanation(client):
    r = result(client, address="99 REMOTE STREET")
    assert (r["score"]["points"], r["routes"]) == (0, [])
    assert r["notice"]["code"] == "no_qualifying_stops"


def test_data_unavailable(tmp_path):
    empty = TestClient(
        create_app(
            Calculator(tmp_path, Geocoder(load_places(), httpx.MockTransport(address_search)))
        )
    )
    assert error(empty, address=SECRET)["code"] == "data_unavailable"
    assert empty.get("/api/health").status_code == 503


# Input checks


@pytest.mark.parametrize("body", [
    {},
    {"version": "v5"},
    {"version": "v3", "address": SECRET},
    {"version": 5, "address": SECRET},
    {"address": SECRET},
    {"version": "v5", "address": "ab"},
    {"version": "v5", "address": "x" * 151},
    {"version": "v5", "address": "10 TEST\nSTREET"},
    {"version": "v5", "address": ["10 TEST STREET"]},
    {"version": "v5", "address": SECRET, "place_id": "nycpad:venue:1"},
    {"version": "v5", "place_id": "../../etc/passwd"},
    {"version": "v5", "place_id": "nycpad:venue:1&x=1"},
    {"version": "v5", "address": SECRET, "pin": {"lat": 0, "lon": 0}},
    {"version": "v5", "address": SECRET, "pin": {"lat": "40.75", "lon": -73.98}},
    {"version": "v5", "address": SECRET, "pin": {"lat": 40.75}},
    {"version": "v5", "address": SECRET, "score": 5},
])  # fmt: skip
def test_bad_input_is_refused_without_echoing_it(client, body):
    response = client.post("/api/calculate", json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
    assert "TEST" not in response.text and "passwd" not in response.text


def test_infinite_coordinates_are_refused(client):
    raw = '{"version": "v5", "address": "10 TEST STREET", "pin": {"lat": NaN, "lon": Infinity}}'
    response = client.post(
        "/api/calculate", content=raw, headers={"content-type": "application/json"}
    )
    assert response.status_code == 422


def test_large_bodies_are_refused_even_without_a_length(client):
    def chunks():
        for _ in range(10):
            yield b"x" * 1000

    assert client.post("/api/calculate", content=chunks()).status_code == 413


def test_rate_limit(calculator):
    limited = TestClient(create_app(calculator, {"calculate": 2, "suggest": 1}))
    codes = [
        limited.post("/api/calculate", json={"version": "v5", "address": SECRET}).status_code
        for _ in range(3)
    ]
    assert codes == [200, 200, 429]
    assert limited.post("/api/suggest", json={"text": "10 test"}).status_code == 200
    blocked = limited.post("/api/suggest", json={"text": "10 test"})
    assert (blocked.status_code, blocked.json()["error"]["code"]) == (429, "rate_limited")
    assert blocked.headers["retry-after"] == "60"


def test_rate_limit_refills_and_is_per_client():
    now = [0.0]
    limiter = RateLimiter(2, clock=lambda: now[0])
    assert [limiter.allow("a") for _ in range(3)] == [True, True, False]
    assert limiter.allow("b")
    now[0] = 30
    assert [limiter.allow("a") for _ in range(2)] == [True, False]


def test_ipv6_neighbours_share_a_limit():
    assert client_key("2001:db8:1:2::1") == client_key("2001:db8:1:2:ffff::9")
    assert client_key("2001:db8:1:2::1") != client_key("2001:db8:1:3::1")
    assert client_key("::ffff:192.0.2.1") == client_key("192.0.2.1")


# Privacy


def test_addresses_are_never_logged(client, calculator, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    calculate(client, address=SECRET)
    calculate(client, address="slow")

    def broken(*args, **kwargs):
        raise RuntimeError(f"failed for {SECRET}")

    monkeypatch.setattr(service, "count", broken)
    assert error(client, address=SECRET)["code"] == "unexpected"
    assert "calculation failed: RuntimeError" in caplog.text
    ours = [r.getMessage() for r in caplog.records]
    assert not any("TEST" in m.upper() and "STREET" in m.upper() for m in ours), ours


def test_security_headers_on_success_and_error(client):
    for response in (
        client.get("/api/health"),
        client.get("/nope"),
        client.post("/api/calculate", json={}),
    ):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cache-control"] == "no-store"
        assert "default-src 'none'" in response.headers["content-security-policy"]
        assert "strict-transport-security" in response.headers
        assert "access-control-allow-origin" not in response.headers
        assert "set-cookie" not in response.headers


def test_results_expire_and_ids_are_unguessable():
    now = [0.0]
    store = ResultStore(ttl_s=60, limit=2, clock=lambda: now[0])
    a, b = store.add({"n": 1}), store.add({"n": 2})
    assert a != b and len(a) >= 43
    assert store.get(a) == {"n": 1}
    store.add({"n": 3})
    assert store.get(a) is None  # over the limit, oldest goes first
    now[0] = 61
    assert store.get(b) is None
    assert store.get("guess") is None


@pytest.mark.parametrize(("a", "b"), [
    ("350 Fifth Ave.", "350 5 AVENUE"), ("89 E. 42nd St", "89 EAST 42 STREET"),
    ("120 b'way", "120 BROADWAY"), ("85-15 257th st", "85-15 257 STREET"),
])  # fmt: skip
def test_address_spellings(a, b):
    assert normalize(a) == normalize(b)


# Subway entrances

ENTRANCES = (
    "gtfs_stop_id,complex_id,entrance_type,entry_allowed,entrance_latitude,entrance_longitude\n"
)


def test_entrances(tmp_path):
    (tmp_path / "e.csv").write_text(
        ENTRANCES + "718; R09,461,Stair,YES,40.75,-73.94\n127,611,Stair,YES,40.755,-73.987\n"
        "127,611,Stair,NO,40.756,-73.986\n"
    )
    (tmp_path / "s.csv").write_text("gtfs_stop_id,complex_id\n127,611\n725,611\n718,461\nR09,461\n")
    build_entrances(tmp_path / "e.csv", tmp_path / "s.csv", tmp_path, 1)
    found = json.loads((tmp_path / "entrances.json").read_text())
    assert found["718"] == found["R09"]  # one entrance, two stations
    assert found["127"]["own"] == [[40.755, -73.987, "Stair"]]  # the exit-only stair is gone
    # No entrance of its own, so only the complex's are known.
    assert (found["725"]["own"], found["725"]["complex"]) == ([], found["127"]["own"])


@pytest.mark.parametrize("row", ["1,1,Stair,YES,north,-73.9", "1,1,Stair,YES,0,0"])
def test_bad_entrances_are_rejected(tmp_path, row):
    (tmp_path / "e.csv").write_text(ENTRANCES + row + "\n")
    (tmp_path / "s.csv").write_text("gtfs_stop_id,complex_id\n1,1\n")
    with pytest.raises(InvalidEntrances):
        build_entrances(tmp_path / "e.csv", tmp_path / "s.csv", tmp_path, 1)
