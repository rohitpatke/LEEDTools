"""A made-up city for tests: a street grid, one transit feed and a fake address search."""

import shutil
from datetime import date
from pathlib import Path

import httpx
from gtfs import MONDAY, Builder
from osm_grid import at, write_grid

from transit_points.config import load_places
from transit_points.download import Download
from transit_points.geocode import Geocoder
from transit_points.service import Calculator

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


def build(root: Path, source: Path | None = None) -> Calculator:
    """source: a zipped schedule to use in place of the made-up one."""
    calc = Calculator(root, Geocoder(load_places(), httpx.MockTransport(address_search)))
    source = source or schedule().zip(root / "feed.zip")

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


def schedule() -> Builder:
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
    return b
