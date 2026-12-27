"""One calculation, from address to stored result."""

from __future__ import annotations

import json
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import shapely

from . import evidence
from .choices import score_range
from .config import (
    Feeds,
    Places,
    Rules,
    Settings,
    Version,
    load_classifications,
    load_feeds,
    load_places,
    load_rules,
    load_settings,
)
from .counter import DAYS, CountedRoute, NearbyStop, Result, count, read_schedules
from .errors import describe
from .geo import MILE_M, haversine_m, to_xy
from .geocode import GeocodeError, Geocoder, Place
from .places import PlaceStore
from .store import Store
from .turns import Busy, Turns
from .walk import Point, Walk, WalkNetwork

STEPS = ("locating", "finding_stops", "counting_trips", "scoring")
NEW_YORK = ZoneInfo("America/New_York")


class CalculationError(Exception):
    def __init__(self, code: str, **extra):
        super().__init__(code)
        self.detail = describe(code, **extra)


@dataclass(frozen=True)
class Target:
    """A place where a walk to a stop can end: the stop itself or a station entrance."""

    feed: str
    station_id: str
    lat: float
    lon: float
    kind: str


@dataclass(frozen=True)
class Reached:
    stop: NearbyStop
    target: Target
    walk: Walk | None
    entrance: int  # which entrance the walk starts from, counting from 0


class Data:
    """Everything the calculator reads, loaded once and shared between requests."""

    def __init__(self, feeds: Store, places: PlaceStore, settings: Settings):
        self.folders = feeds.loaded()
        walk_folder = places.walk.folder()
        if not self.folders or walk_folder is None:
            raise CalculationError("data_unavailable")
        self.network = WalkNetwork(walk_folder)
        entrances = places.load_entrances()
        choice = settings.station_entrances.value
        self.targets: list[Target] = []
        self.without_entrances: set[tuple[str, str]] = set()
        for feed_id, folder in self.folders.items():
            for station_id, lat, lon in _stops(folder):
                spots = []
                if feed_id == places.places.entrances.feed:
                    known = entrances.get(station_id, {"own": [], "complex": []})
                    # A few stations have no entrance of their own, only the complex's.
                    spots = known[choice] or known["complex"]
                    if not spots:
                        self.without_entrances.add((feed_id, station_id))
                if spots:
                    self.targets += [
                        Target(feed_id, station_id, *spot[:2], f"entrance ({spot[2].lower()})")
                        for spot in spots
                    ]
                else:
                    self.targets.append(Target(feed_id, station_id, lat, lon, "stop"))
        self.xy = to_xy([t.lat for t in self.targets], [t.lon for t in self.targets])

    def near(self, site: Point, miles: float) -> list[Target]:
        gap = ((self.xy - to_xy(*site)[0]) ** 2).sum(axis=1)
        return [self.targets[i] for i in (gap <= (miles * MILE_M) ** 2).nonzero()[0]]


def weekend_note(result: Result) -> str:
    if len(result.weekend_days) == 1:
        return "the weekend day with the most"
    saturday, sunday = (result.totals_by_day[d] for d in result.weekend_days)
    counts = f"Saturday {saturday:,}, Sunday {sunday:,}"
    if result.weekend_has_empty_day:
        return f"{counts}. Counts as zero because one day has no trips"
    if bool(saturday) != bool(sunday):
        return f"{counts}, averaged. Confirm with your LEED reviewer, because one day has no trips"
    return f"{counts}, averaged as v4 requires"


def _stops(folder: Path) -> list[tuple[str, float, float]]:
    con = duckdb.connect()
    try:
        return con.execute(
            "SELECT station_id, lat, lon FROM read_parquet(?)", [str(folder / "stops.parquet")]
        ).fetchall()
    finally:
        con.close()


class ResultStore:
    """Finished results, in memory only, under unguessable ids that expire."""

    def __init__(self, ttl_s: float = 3600, limit: int = 300, clock=time.monotonic):
        self.ttl_s, self.limit, self.clock = ttl_s, limit, clock
        self._items: OrderedDict[str, tuple[float, dict]] = OrderedDict()
        self._lock = threading.Lock()

    def _drop_old(self) -> None:
        now = self.clock()
        while self._items:
            oldest = next(iter(self._items))
            if self._items[oldest][0] > now and len(self._items) <= self.limit:
                break
            del self._items[oldest]

    def add(self, result: dict) -> str:
        result_id = secrets.token_urlsafe(32)
        with self._lock:
            self._items[result_id] = (self.clock() + self.ttl_s, result)
            self._drop_old()
        return result_id

    def get(self, result_id: str) -> dict | None:
        with self._lock:
            self._drop_old()
            item = self._items.get(result_id)
        return item[1] if item else None


class Calculator:
    def __init__(self, data_dir: Path, geocoder: Geocoder | None = None):
        self.feeds: Feeds = load_feeds()
        self.places: Places = load_places()
        self.rules: Rules = load_rules()
        self.settings: Settings = load_settings()
        self.classifications = load_classifications()
        self.feed_store = Store(data_dir / "feeds", self.feeds)
        self.place_store = PlaceStore(data_dir / "places", self.places, self.feeds.limits)
        self.geocoder = geocoder or Geocoder(self.places)
        self.results = ResultStore()
        self.turns = Turns(at_once=4, waiting=16, wait_s=30)
        self._lock = threading.Lock()
        self._loaded: tuple[tuple, Data] | None = None

    def data(self) -> Data:
        """The live data. Reloaded when the scheduled job has swapped in something new."""
        versions = (
            tuple(self.feed_store.loaded().values()),
            self.place_store.walk.folder(),
            self.place_store.entrances.folder(),
        )
        with self._lock:
            if self._loaded is None or self._loaded[0] != versions:
                self._loaded = versions, Data(self.feed_store, self.place_store, self.settings)
            return self._loaded[1]

    def locate(self, address: str | None, place_id: str | None) -> Place:
        try:
            return self.geocoder.by_id(place_id) if place_id else self.geocoder.find(address or "")
        except GeocodeError as error:
            matches = [{"place_id": m.place_id, "label": m.label} for m in error.matches]
            raise CalculationError(
                error.code, **({"matches": matches} if matches else {})
            ) from None

    def reach(self, data: Data, entrances: Sequence[Point]) -> list[Reached]:
        """The shortest walk to each stop from any of the building's entrances."""
        best: dict[tuple[str, str], Reached] = {}
        for i, entrance in enumerate(entrances):
            for r in self._reach_from(data, entrance, i):
                key = r.stop.feed, r.stop.station_id
                known = best.get(key)
                if known is None or (
                    r.walk and (known.walk is None or r.walk.distance_m < known.walk.distance_m)
                ):
                    best[key] = r
        return list(best.values())

    def _reach_from(self, data: Data, site: Point, entrance: int) -> list[Reached]:
        """The walk to each stop near one entrance. Stations use their own closest entrance."""
        m = self.places.measuring
        targets = data.near(site, m.search_mi)
        origin, walks = data.network.measure(
            site, [(t.lat, t.lon) for t in targets], m.walk_limit_mi * MILE_M, m.max_snap_m
        )
        if origin is None:
            raise CalculationError("no_walking_path")
        best: dict[tuple[str, str], tuple[Target, Walk | None]] = {}
        for target, walk in zip(targets, walks, strict=True):
            key = target.feed, target.station_id
            known = best.get(key)
            if known is None or (walk and (not known[1] or walk.distance_m < known[1].distance_m)):
                best[key] = target, walk
        return [
            Reached(
                NearbyStop(
                    feed,
                    station,
                    walk.distance_m / MILE_M if walk else None,
                    reachable=walk is not None,
                ),
                target,
                walk,
                entrance,
            )
            for (feed, station), (target, walk) in best.items()
        ]

    @contextmanager
    def _turn(self) -> Iterator[None]:
        """Held only while computing, never while sending, so a slow reader cannot keep it."""
        try:
            with self.turns.turn():
                yield
        except Busy:
            raise CalculationError("busy") from None

    def run(
        self,
        version: Version,
        address: str | None = None,
        place_id: str | None = None,
        pin: Point | None = None,
        entrance_confirmed: bool = False,
        more_entrances: Sequence[Point] = (),
        coverage_checked: bool = False,
    ) -> Iterator[dict]:
        """Yields {"step": ...} as each step starts, then {"result": ...}."""
        yield {"step": "locating"}
        with self._turn():
            data = self.data()
        place = self.locate(address, place_id)
        entrances = [pin or (place.lat, place.lon), *more_entrances]
        for entrance in entrances:
            if not data.network.contains(*entrance):
                raise CalculationError("outside_nyc")
            moved = float(haversine_m(place.lat, place.lon, *entrance))
            if moved > self.places.measuring.max_pin_move_mi * MILE_M:
                raise CalculationError("pin_too_far")

        yield {"step": "finding_stops"}
        with self._turn():
            reached = self.reach(data, entrances)

        yield {"step": "counting_trips"}
        with self._turn():
            stops = [r.stop for r in reached]
            schedules = read_schedules(stops, data.folders)

            def counted(**changes: bool | str) -> Result:
                settings = self.settings.with_values(**changes) if changes else self.settings
                feeds = self.feeds.feeds
                return count(stops, data.folders, feeds, version, self.rules, settings, schedules)

            result = counted()
            boarding = counted(count_requires_boarding=True)
            stricter = counted(average_weekend_needs_both_days=True)
            classifications = [
                note
                for c in self.classifications
                if (
                    note := evidence.classification(
                        c, result, counted(**{c.setting: c.alternative})
                    )
                )
            ]

        yield {"step": "scoring"}
        with self._turn():
            choices = score_range(result, self.rules, self.settings)
            report = self.report(
                result, place, entrances, pin is not None, entrance_confirmed, reached, data
            )
            report["completeness"] = evidence.completeness(
                entrances,
                self.feeds,
                data.folders,
                self.feed_store.refused(),
                coverage_checked,
                result,
                self.rules.versions[version],
            )
            report["boarding_only"] = {
                "points": boarding.score.points,
                "weekday_trips": boarding.score.weekday,
                "weekend_trips": boarding.score.weekend,
            }
            report["choices"] = evidence.score_choices(result, choices)
            report["classifications"] = classifications
            report["zero_day"] = evidence.zero_day(result, stricter)
            report["checklist"] = evidence.checklist(
                report, self.rules, self.rules.versions[version]
            )
            report["standing"] = evidence.standing(report["checklist"])
        report["result_id"] = self.results.add(report)
        yield {"result": report}

    def report(
        self,
        result: Result,
        place: Place,
        entrances: Sequence[Point],
        pinned: bool,
        confirmed: bool,
        reached: list[Reached],
        data: Data,
    ) -> dict:
        rule, score = self.rules.versions[result.version], result.score
        walks = {(r.stop.feed, r.stop.station_id): r for r in reached}
        now = datetime.now(NEW_YORK)
        site = entrances[0]
        moved_m = float(haversine_m(place.lat, place.lon, *site))

        days = (result.weekday, *result.weekend_days)

        def checks(r: CountedRoute) -> list[str]:
            found, feed = walks[r.feed, r.station_id], self.feeds.feeds[r.feed]
            exact = found.target.kind != "stop" or not (
                feed.walks_need_checking or r.mode in ("commuter_rail", "ferry")
            )
            limit = self.rules.distance_limits_mi[r.mode]
            return evidence.walk_checks(r, limit, found.walk.end_hop_m, exact, self.places)

        def by_name(trips: Sequence[int]) -> dict[str, int]:
            return dict(zip(DAYS, trips, strict=True))

        def spot(feed: str, station_id: str) -> dict:
            r = walks[feed, station_id]
            return {
                "lat": r.target.lat,
                "lon": r.target.lon,
                "walk_ends_at": r.target.kind,
                "entrance": r.entrance + 1,
            }

        routes = [
            {
                "agency": r.agency,
                "route": r.route,
                "mode": r.mode,
                "stop": r.stop_name,
                "stop_id": r.station_id,
                "direction": r.heading,
                "walk_mi": round(r.distance_mi, 3),
                "weekday_trips": r.by_day[result.weekday],
                "weekend_trips": result.weekend_trips(r),
                "share": evidence.shares(score, r.by_day[result.weekday], result.weekend_trips(r)),
                "by_day": by_name(r.by_day),
                "drop_off_only": by_name(r.drop_off_only_by_day),
                "other_direction": r.other_direction_by_day
                and {"direction": r.other_heading, "by_day": by_name(r.other_direction_by_day)},
                "checks": checks(r),
                **spot(r.feed, r.station_id),
                "path": [
                    [round(a, 6), round(b, 6)] for a, b in walks[r.feed, r.station_id].walk.path
                ],
                "schedules": [
                    {"day": DAYS[d], "departures": list(r.departures.get(d, ()))} for d in days
                ],
            }
            for r in result.routes
        ]
        excluded = [
            {
                "agency": e.agency,
                "route": e.route,
                "mode": e.mode,
                "stop": e.stop_name,
                "stop_id": e.station_id,
                "walk_mi": None if e.distance_mi is None else round(e.distance_mi, 3),
                "reason": e.reason,
                **spot(e.feed, e.station_id),
            }
            for e in result.excluded
        ]
        feed_ids = list(data.folders)
        return {
            "estimate_only": True,
            "version": result.version,
            "version_label": rule.label,
            "credit": rule.credit,
            "scope": rule.scope,
            "address": place.label,
            "site": {
                "lat": site[0],
                "lon": site[1],
                "address_lat": place.lat,
                "address_lon": place.lon,
                "pin_moved": pinned,
                "pin_moved_ft": round(moved_m * 3.28084) if pinned else 0,
                "entrances": [{"lat": lat, "lon": lon} for lat, lon in entrances],
                "entrance_confirmed": confirmed,
            },
            "generated_at": now.isoformat(timespec="seconds"),
            "score": {
                "points": score.points,
                "max_points": score.max_points,
                "base_points": score.base_points,
                "bonus_points": score.bonus_points,
                "table": score.table,
                "weekday_trips": score.weekday,
                "weekend_trips": score.weekend,
                "weekday": DAYS[result.weekday],
                "weekend_days": [DAYS[d] for d in result.weekend_days],
                "weekend_label": "Weekend average"
                if rule.weekend_basis == "average"
                else DAYS[result.weekend_days[0]],
                "weekend_note": weekend_note(result),
                "extra_point": evidence.extra_point(score, rule, self.settings),
                "next_tier": asdict(score.next_tier) if score.next_tier else None,
            },
            "trips_by_day": by_name(result.totals_by_day),
            "distance_limits_mi": self.rules.distance_limits_mi,
            "areas": self.areas(data, entrances),
            "routes": routes,
            "excluded": excluded,
            "notice": None if routes else describe("no_qualifying_stops"),
            "warnings": self.warnings(data, reached, now),
            "assumptions": self.assumptions(result.version, pinned, len(entrances), confirmed),
            "not_evaluated": rule.not_evaluated,
            "rules": {
                "version": self.rules.rules_version,
                "note": rule.threshold_note or self.rules.verify_note,
                "references": [r.model_dump() for r in rule.references],
                "tiers": [
                    t.model_dump()
                    for t in (rule.tiers if score.table == "main" else rule.commuter_only_tiers)
                ],
            },
            "data": [self._feed_dates(f) for f in feed_ids] + self._place_dates(),
        }

    def areas(self, data: Data, entrances: Sequence[Point]) -> list[dict]:
        """The walking areas for the map, widest first so the smaller one is drawn on top."""
        limits = sorted(set(self.rules.distance_limits_mi.values()), reverse=True)
        shapes = [
            shapely.union_all(from_each)
            for from_each in zip(
                *(
                    data.network.areas(
                        e, [mi * MILE_M for mi in limits], self.places.measuring.max_snap_m
                    )
                    for e in entrances
                ),
                strict=True,
            )
        ]
        return [
            {
                "miles": mi,
                "modes": [m for m, v in self.rules.distance_limits_mi.items() if v == mi],
                "shape": json.loads(shapely.to_geojson(shapely.set_precision(shape, 1e-6))),
            }
            for mi, shape in zip(limits, shapes, strict=True)
        ]

    def warnings(self, data: Data, reached: list[Reached], now: datetime) -> list[str]:
        notes = [*self.feed_store.warnings(now.date()), *self.place_store.warnings()]
        if any((r.stop.feed, r.stop.station_id) in data.without_entrances for r in reached):
            notes.append(
                "A nearby subway station has no listed entrance, so its map point is used."
            )
        return notes

    def assumptions(
        self, version: Version, pinned: bool, entrances: int, confirmed: bool
    ) -> list[str]:
        rule, m = self.rules.versions[version], self.places.measuring
        start = "the pin you placed" if pinned else "the city's map point for the address"
        what = "it is a functional entrance"
        if entrances > 1:
            start = f"whichever of the {entrances} entrances you placed is closest to the stop"
            what = "they are functional entrances"
        return [
            rule.day_note,
            f"Walks start at {start}. You confirmed that {what}."
            if confirmed
            else f"Walks start at {start}. Nobody has confirmed that {what}.",
            "Walks follow streets, sidewalks and paths in OpenStreetMap, plus a straight hop of "
            f"at most {m.max_snap_m:g} meters at each end.",
            "Walks to rail and ferry stops outside the subway end at the agency's map point.",
            *(s.why for _, s in self.settings),
        ]

    def _feed_dates(self, feed_id: str) -> dict:
        meta, terms = self.feed_store.meta(feed_id), self.feeds.feeds[feed_id].terms
        return {
            "name": meta["agency"],
            "downloaded": meta["downloaded_at"][:10],
            "week_of": meta["week_start"],
            "covers_to": meta["coverage_end"],
            "published": meta["published"],
            "url": meta["url"],
            "sha256": meta["sha256"],
            "terms": {
                "url": terms.url,
                "version": terms.version,
                "reviewed": terms.reviewed.isoformat(),
                "summary": terms.summary,
                "confirmed": not self.feed_store.permissions.unconfirmed(
                    feed_id, self.feeds.feeds[feed_id]
                ),
            },
        }

    def _place_dates(self) -> list[dict]:
        rows = []
        for name, slot in (
            ("OpenStreetMap walking network", self.place_store.walk),
            ("MTA subway entrances", self.place_store.entrances),
            ("OpenStreetMap background map", self.place_store.tiles),
        ):
            if meta := slot.meta():
                rows.append(
                    {
                        "name": name,
                        "downloaded": meta["downloaded_at"][:10],
                        "published": meta.get("map_date") or meta["published"],
                        "url": meta.get("url"),
                        "sha256": meta.get("sha256"),
                    }
                )
        return rows
