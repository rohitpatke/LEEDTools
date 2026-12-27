"""Recounts random stops straight from the raw zips, without DuckDB or the app's counting code.

Usage: python scripts/cross_check.py ZIP FEED_ID [SAMPLES]
Compares boardable departures per route, direction, stop and calendar day with the Parquet files.
"""

import collections
import csv
import io
import random
import sys
import zipfile
from datetime import date, datetime, timedelta

import duckdb

from transit_points.config import load_feeds
from transit_points.store import Store

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def rows(archive, name):
    for path in archive.namelist():
        if path.rsplit("/", 1)[-1] == name:
            yield from csv.DictReader(io.TextIOWrapper(archive.open(path), "utf-8-sig"))


def main(zip_path, feed_id, samples=40):
    from pathlib import Path

    store = Store(Path("data/feeds"), load_feeds())
    folder, meta = store.folder(feed_id), store.meta(feed_id)
    monday = date.fromisoformat(meta["week_start"])
    kinds = load_feeds().feeds[feed_id].route_types
    archive = zipfile.ZipFile(zip_path)
    routes = {r["route_id"] for r in rows(archive, "routes.txt") if r["route_type"] in kinds}
    trips = {t["trip_id"]: t for t in rows(archive, "trips.txt") if t["route_id"] in routes}
    parent = {
        s["stop_id"]: s.get("parent_station") or s["stop_id"] for s in rows(archive, "stops.txt")
    }
    chosen = set(
        random.Random(1).sample(  # noqa: S311
            sorted(set(parent.values())), min(samples, len(set(parent.values())))
        )
    )  # noqa: S311

    states_direction = all(t.get("direction_id") for t in trips.values())
    calendar = list(rows(archive, "calendar.txt"))
    changes = {
        (c["service_id"], c["date"]): c["exception_type"]
        for c in rows(archive, "calendar_dates.txt")
    }

    def runs(service, day):
        text = f"{day:%Y%m%d}"
        if (service, text) in changes:
            return changes[service, text] == "1"
        return any(
            c["service_id"] == service
            and c["start_date"] <= text <= c["end_date"]
            and c[DAYS[day.weekday()]] == "1"
            for c in calendar
        )

    services = {t["service_id"] for t in trips.values()}
    dates = {
        s: [d for d in (monday + timedelta(days=i) for i in range(-2, 7)) if runs(s, d)]
        for s in services
    }
    last, calls = {}, []
    for call in rows(archive, "stop_times.txt"):
        trip, sequence = call["trip_id"], int(call["stop_sequence"])
        last[trip] = max(last.get(trip, 0), sequence)
        if trip in trips and parent[call["stop_id"]] in chosen:
            calls.append((trip, sequence, call))
    expected = collections.Counter()
    for trip, sequence, call in calls:
        if sequence == last[trip] or call.get("pickup_type") in ("1", "2"):
            continue
        h, m, s = map(int, call["departure_time"].split(":"))
        info = trips[trip]
        for day in dates[info["service_id"]]:
            moment = datetime(day.year, day.month, day.day) + timedelta(
                hours=h, minutes=m, seconds=s
            )
            offset = (moment.date() - monday).days
            if 0 <= offset <= 6:
                expected[
                    info["route_id"], info["direction_id"], parent[call["stop_id"]], offset
                ] += 1
    actual = {
        tuple(r[:4]): r[4]
        for r in duckdb.connect()
        .execute(
            """SELECT route_id, CASE WHEN ? THEN direction_id ELSE '' END AS direction,
                      station_id, dow, count(*) FROM read_parquet(?)
           WHERE boardable AND station_id IN (SELECT unnest(?::VARCHAR[])) GROUP BY ALL""",
            [states_direction, str(folder / "departures.parquet"), sorted(chosen)],
        )
        .fetchall()
    }
    same = dict(expected) == actual
    print(
        f"{feed_id}: {len(expected)} counts, {sum(expected.values())} departures at "
        f"{len(chosen)} stops: {'MATCH' if same else 'DIFFERENT'}"
    )
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], *map(int, sys.argv[3:4])))
