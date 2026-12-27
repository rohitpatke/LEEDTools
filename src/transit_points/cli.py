"""Command line: update the feeds, check their status, count trips."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path

import duckdb

from .config import Terms, load_feeds, load_places, load_rules, load_settings
from .counter import DAYS, NearbyStop, Result, count
from .places import PlaceStore
from .schedule import run_forever
from .store import Store

EARTH_MI = 3958.7613
PROVISIONAL = (
    "Distances are straight lines, not walking distances, so this can overcount. "
    "Use the API for walking distances."
)


def straight_line_mi(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    a, b = math.radians(lat1), math.radians(lat2)
    h = (
        math.sin((b - a) / 2) ** 2
        + math.cos(a) * math.cos(b) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_MI * math.asin(math.sqrt(h))


def stops_near(store: Store, lat: float, lon: float, radius_mi: float) -> list[NearbyStop]:
    found = []
    for feed_id, folder in store.loaded().items():
        con = duckdb.connect()
        rows = con.execute(
            "SELECT station_id, lat, lon FROM read_parquet(?)", [str(folder / "stops.parquet")]
        ).fetchall()
        con.close()
        for station_id, stop_lat, stop_lon in rows:
            distance = straight_line_mi(lat, lon, stop_lat, stop_lon)
            if distance <= radius_mi:
                found.append(NearbyStop(feed_id, station_id, distance))
    return found


def clock(secs: int) -> str:
    return f"{secs // 3600:02}:{secs % 3600 // 60:02}"


def assumptions(result: Result) -> list[str]:
    rules, settings = load_rules(), load_settings()
    rule = rules.versions[result.version]
    notes = [rule.day_note, *rule.not_evaluated]
    notes += [f"{name} = {s.value}: {s.why}" for name, s in settings]
    return notes


def print_result(result: Result, store: Store, provisional: bool, times: bool) -> None:
    rules, s = load_rules(), result.score
    rule = rules.versions[result.version]
    weekday, weekend = DAYS[result.weekday], " and ".join(DAYS[d] for d in result.weekend_days)
    if len(result.weekend_days) > 1:
        weekend += " average"
    print(
        f"{rule.label} ({rule.credit}), estimate only. Rules {rules.rules_version}, "
        f"{rule.threshold_note or rules.verify_note}."
    )
    print(
        f"\n{s.points} of {s.max_points} points"
        + (f" ({s.base_points} + {s.bonus_points} for route diversity)" if s.bonus_points else "")
    )
    if s.table != "main":
        print("Scored on the v4 table for sites served only by commuter rail or ferry.")
    print(f"Weekday trips ({weekday}): {s.weekday}\nWeekend trips ({weekend}): {s.weekend}")
    if s.next_tier:
        n = s.next_tier
        print(
            f"Next tier ({n.points} points) needs {n.weekday_required}/{n.weekend_required}: "
            f"{n.weekday_needed} more weekday, {n.weekend_needed} more weekend."
        )
    print(
        "Trips by day: "
        + ", ".join(f"{d[:3]} {t}" for d, t in zip(DAYS, result.totals_by_day, strict=True))
    )

    print(
        f"\n{'Agency':<40}{'Route':<16}{'Stop':<38}{'Dir':<5}{'Miles':<7}{'Wkday':>6}{'Wkend':>6}"
    )
    for r in result.routes:
        miles = "" if r.distance_mi is None else f"{r.distance_mi:.2f}"
        print(
            f"{r.agency[:39]:<40}{r.route[:15]:<16}{r.stop_name[:37]:<38}{r.direction_id:<5}"
            f"{miles:<7}{r.by_day[result.weekday]:>6}{result.weekend_trips(r):>6}"
        )
        if times:
            for day in (result.weekday, *result.weekend_days):
                print(f"    {DAYS[day]}: " + " ".join(clock(t) for t in r.departures.get(day, ())))
    print(f"\n{len(result.excluded)} route and stop pairs left out (use --json for reasons).")

    print("\nWarnings")
    if provisional:
        print(f"  - {PROVISIONAL}")
    for note in store.warnings(date.today()):
        print(f"  - {note}")
    print("\nAssumptions")
    for note in assumptions(result):
        print(f"  - {note}")
    print("\nData")
    for feed_id in store.loaded():
        meta = store.meta(feed_id)
        print(
            f"  - {meta['agency']}: downloaded {meta['downloaded_at'][:10]}, "
            f"week of {meta['week_start']}"
        )


def print_terms(terms: Terms) -> None:
    print(f"    {terms.summary}")
    print(
        f"    Commercial use: {terms.commercial_use.replace('_', ' ')}. "
        f"Reviewed: {terms.reviewed or 'never'}. Version: {terms.version}."
    )
    print(f"    {terms.url or 'No terms page'}")


def parse_point(text: str) -> tuple[float, float]:
    try:
        lat, lon = (float(part) for part in text.split(","))
    except ValueError as error:
        raise argparse.ArgumentTypeError("use LAT,LON") from error
    if not (40.45 <= lat <= 40.95 and -74.30 <= lon <= -73.65):
        raise argparse.ArgumentTypeError("that point is outside New York City")
    return lat, lon


def parse_stop(text: str) -> NearbyStop:
    feed, _, station = text.partition(":")
    if feed not in load_feeds().feeds or not station:
        raise argparse.ArgumentTypeError("use FEED:STOP_ID, for example mta_subway:631")
    return NearbyStop(feed, station)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="transit-points", description=__doc__)
    parser.add_argument("--data", type=Path, default=Path(os.environ.get("DATA_DIR", "data")))
    commands = parser.add_subparsers(dest="command", required=True)
    update = commands.add_parser("update", help="download, check and preprocess the feeds")
    update.add_argument(
        "--only",
        action="append",
        choices=[*load_feeds().feeds, "walk", "entrances", "tiles"],
        help="update just this source (repeatable)",
    )
    commands.add_parser("schedule", help="keep everything up to date until stopped")
    commands.add_parser("status", help="show what is loaded")
    commands.add_parser("terms", help="show the terms of each feed, and whether it may be used")
    counting = commands.add_parser("count", help="count trips and score them")
    counting.add_argument("--version", required=True, choices=list(load_rules().versions))
    where = counting.add_mutually_exclusive_group(required=True)
    where.add_argument(
        "--near",
        type=parse_point,
        metavar="LAT,LON",
        help="use stops within a straight-line distance (provisional)",
    )
    where.add_argument("--stop", type=parse_stop, action="append", metavar="FEED:STOP_ID")
    counting.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="change a setting for this run",
    )
    counting.add_argument("--times", action="store_true", help="print every departure")
    counting.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    feeds, rules = load_feeds(), load_rules()
    store = Store(args.data / "feeds", feeds)

    if args.command == "update":
        failed = 0
        today = date.today()
        places = PlaceStore(args.data / "places", load_places(), feeds.limits)
        for name in args.only or [*feeds.feeds, "walk", "entrances", "tiles"]:
            if name == "walk":
                slot, attempt = places.walk, places.update_walk(today)
            elif name == "entrances":
                slot, attempt = places.entrances, places.update_entrances(today)
            elif name == "tiles":
                slot, attempt = places.tiles, places.update_tiles(today)
            else:
                slot, attempt = store.slot(name), store.update(name, today)
            meta = slot.meta()
            if attempt["ok"]:
                detail = f", week of {meta['week_start']}" if "week_start" in meta else ""
                print(f"{name}: ok{detail}", flush=True)
            elif attempt.get("refused"):
                print(f"{name}: skipped, {attempt['error']}.", flush=True)
            else:
                failed += 1
                kept = f" Keeping the copy from {meta['downloaded_at'][:10]}." if meta else ""
                print(f"{name}: FAILED, {attempt['error']}.{kept}", flush=True)
        return 1 if failed else 0

    if args.command == "schedule":
        run_forever(args.data, feeds)

    if args.command == "terms":
        refused = store.refused()
        for feed_id, feed in feeds.feeds.items():
            state = "in use"
            if feed_id in refused:
                state = f"OFF, {refused[feed_id]}"
            elif store.permissions.unconfirmed(feed_id, feed):
                state = "in use, permission not confirmed"
            print(f"{feed_id}: {state}")
            print_terms(feed.terms)
        for other in feeds.not_loaded:
            print(f"{other.name}: not loaded, {other.why}")
            if other.terms:
                print_terms(other.terms)
        return 0

    if args.command == "status":
        for feed_id in feeds.feeds:
            meta = store.meta(feed_id)
            print(
                f"{feed_id}: "
                + (
                    f"downloaded {meta['downloaded_at'][:10]}, covers {meta['coverage_start']} to "
                    f"{meta['coverage_end']}, week of {meta['week_start']}, "
                    f"{meta['trips_in_week']} trips"
                    if meta
                    else "not loaded"
                )
            )
        return 0

    settings = load_settings()
    try:
        changes = dict(item.split("=", 1) for item in args.set)
        settings = settings.with_values(
            **{k: {"true": True, "false": False}.get(v, v) for k, v in changes.items()}
        )
    except ValueError as error:
        parser.error(str(error))
    radius = max(rules.distance_limits_mi.values())
    stops = stops_near(store, *args.near, radius) if args.near else args.stop
    folders = store.loaded()
    if not folders:
        print("No feeds are loaded. Run: transit-points update", file=sys.stderr)
        return 2
    try:
        result = count(stops, folders, feeds.feeds, args.version, rules, settings)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    if args.json:
        print(
            json.dumps(
                asdict(result)
                | {"warnings": store.warnings(date.today()), "assumptions": assumptions(result)},
                default=str,
            )
        )
    else:
        print_result(result, store, bool(args.near), args.times)
    return 0


if __name__ == "__main__":
    sys.exit(main())
