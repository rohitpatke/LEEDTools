"""Recounts random stops straight from the raw zips, without DuckDB or the app's counting code.

Usage: python scripts/cross_check.py ZIP FEED_ID [SAMPLES]
Compares counted trips and boardable trips per route, direction, stop and calendar day with the
Parquet files.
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
    if load_feeds().feeds[feed_id].merge_same_name_stops:
        named = collections.defaultdict(list)
        for s in rows(archive, "stops.txt"):
            named[s["stop_name"].strip()].append(s["stop_id"])
        parent = {stop: min(group) for group in named.values() for stop in group}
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
    first, last, calls, whole = {}, {}, [], collections.defaultdict(list)
    for call in rows(archive, "stop_times.txt"):
        trip, sequence = call["trip_id"], int(call["stop_sequence"])
        if trip not in trips:
            continue
        first[trip] = min(first.get(trip, sequence), sequence)
        last[trip] = max(last.get(trip, 0), sequence)
        whole[trip].append((sequence, call["stop_id"], call["departure_time"]))
        if parent[call["stop_id"]] in chosen:
            calls.append((trip, sequence, call))

    # One vehicle listed twice on a day: same route, direction, vehicle, stops and times.
    kept, repeated = {}, set()
    for trip in sorted(whole):
        info = trips[trip]
        what = (
            info["route_id"],
            info.get("direction_id"),
            info.get("trip_short_name") or info.get("block_id") or "",
            tuple((stop, time) for _, stop, time in sorted(whole[trip])),
        )
        for day in dates[info["service_id"]]:
            if kept.setdefault((day, what), trip) != trip:
                repeated.add((trip, day))

    visits = collections.defaultdict(list)  # a loop passes one stop twice in a trip
    for trip, sequence, call in calls:
        on = call.get("pickup_type") not in ("1", "2") and sequence != last[trip]
        off = call.get("drop_off_type") not in ("1", "2") and sequence != first[trip]
        h, m, s = map(int, call["departure_time"].split(":"))
        info = trips[trip]
        for day in dates[info["service_id"]]:
            moment = datetime(day.year, day.month, day.day) + timedelta(
                hours=h, minutes=m, seconds=s
            )
            offset = (moment.date() - monday).days
            if 0 <= offset <= 6 and (trip, day) not in repeated:
                visits[trip, day, parent[call["stop_id"]]].append(
                    (not (on or off), not on, moment, offset, info)
                )
    expected = collections.Counter()
    for (_, _, station), seen in visits.items():
        useless, cannot_board, _, offset, info = min(seen, key=lambda v: v[:3])
        key = info["route_id"], info["direction_id"], station, offset
        if not useless:
            expected[*key, "counted"] += 1
        if not cannot_board:
            expected[*key, "boardable"] += 1
    actual = {
        (*r[:4], kind): n
        for r in duckdb.connect()
        .execute(
            """SELECT route_id, CASE WHEN ? THEN direction_id ELSE '' END AS direction,
                      station_id, dow, count(*) FILTER (serves_riders),
                      count(*) FILTER (boardable) FROM read_parquet(?)
           WHERE station_id IN (SELECT unnest(?::VARCHAR[])) GROUP BY ALL""",
            [states_direction, str(folder / "departures.parquet"), sorted(chosen)],
        )
        .fetchall()
        for kind, n in zip(("counted", "boardable"), r[4:], strict=True)
        if n
    }
    same = dict(expected) == actual
    print(
        f"{feed_id}: {len(expected)} counts of {sum(expected.values())} trips at "
        f"{len(chosen)} stops: {'MATCH' if same else 'DIFFERENT'}"
    )
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], *map(int, sys.argv[3:4])))
