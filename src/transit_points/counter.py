"""Counts trips: one direction and one stop per route, on one weekday and one weekend day."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

from .config import Feed, Rules, Settings, Version, VersionRules
from .scoring import RouteTrips, Score, score

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
NO_ROUTE = "no walking route found"
WEEKDAYS, WEEKEND = range(5), range(5, 7)


@dataclass(frozen=True)
class NearbyStop:
    """A stop to consider. distance_mi is None when the caller has not measured it."""

    feed: str
    station_id: str
    distance_mi: float | None = None
    reachable: bool = True


@dataclass(frozen=True)
class Choice:
    """A stop and direction that LEED would also let a team count for a route."""

    station_id: str
    stop_name: str
    direction_id: str
    heading: str
    distance_mi: float | None
    by_day: tuple[int, ...]


@dataclass(frozen=True)
class CountedRoute:
    feed: str
    agency: str
    route: str
    mode: str
    station_id: str
    stop_name: str
    direction_id: str
    heading: str
    distance_mi: float | None
    by_day: tuple[int, ...]  # Monday first
    drop_off_only_by_day: tuple[int, ...]  # how many of those let riders off but not on
    other_direction_by_day: tuple[int, ...] | None
    other_heading: str | None
    departures: dict[int, tuple[int, ...]] = field(repr=False)  # day -> seconds after midnight
    choices: tuple[Choice, ...] = field(repr=False)  # every eligible one, the counted one included


@dataclass(frozen=True)
class Excluded:
    feed: str
    agency: str
    route: str
    mode: str
    station_id: str
    stop_name: str
    distance_mi: float | None
    reason: str


@dataclass(frozen=True)
class Result:
    version: Version
    weekday: int
    weekend_days: tuple[int, ...]  # one day, or both when the version averages them
    weekend_has_empty_day: bool  # an average that counts as zero because one day has no trips
    totals_by_day: tuple[int, ...]
    routes: list[CountedRoute]
    excluded: list[Excluded]
    score: Score

    def weekend_trips(self, route: CountedRoute) -> float:
        return (
            0 if self.weekend_has_empty_day else mean([route.by_day[d] for d in self.weekend_days])
        )


def mean(values: Sequence[int]) -> float:
    """Exact, and still a whole number where it can be. Two days can only give a half."""
    total = sum(values)
    return total // len(values) if total % len(values) == 0 else total / len(values)


def weekend_figure(by_day: Sequence[int], rule: VersionRules) -> float:
    days = [by_day[d] for d in WEEKEND]
    return mean(days) if rule.weekend_basis == "average" else max(days)


@dataclass
class _Option:
    """One route in one direction at one stop."""

    stop: NearbyStop
    direction: str
    stop_name: str
    heading: str
    rule: VersionRules
    times: dict[int, list[int]] = field(default_factory=lambda: defaultdict(list))
    drop_off_only: dict[int, int] = field(default_factory=lambda: defaultdict(int))
    serves_riders: bool = False

    @property
    def by_day(self) -> tuple[int, ...]:
        return tuple(len(self.times.get(d, ())) for d in range(7))

    def rank(self) -> tuple:
        """More weekday trips, then more weekend trips, then closer, then a stable order."""
        days = self.by_day
        near = self.stop.distance_mi if self.stop.distance_mi is not None else 0.0
        return (
            min(days[d] for d in WEEKDAYS),
            weekend_figure(days, self.rule),
            -near,
            self.stop.station_id,
            self.direction,
        )


def _route_identity(route_id: str, name: str, mode: str, feed: Feed, settings: Settings):
    """Which route a GTFS route_id counts toward, its display name and its mode."""
    is_sbs = bool(feed.sbs_suffix) and route_id.endswith(feed.sbs_suffix)
    if is_sbs:
        mode = settings.sbs_mode.value
        # As BRT it has its own distance limit, so it cannot share a stop with the local bus.
        if settings.merge_sbs_with_local.value and mode == "bus":
            local = route_id.removesuffix(feed.sbs_suffix)
            return local, local, mode
        return route_id, name, mode
    if settings.merge_express_variants.value and route_id in feed.express_variants:
        base = feed.express_variants[route_id]
        return base, base, mode
    if mode == "aerial_tram" and settings.roosevelt_island_tram_is_rail.value:
        mode = "subway"
    return route_id, name, mode


def _read(folder: Path, stations: list[str]) -> list[tuple]:
    con = duckdb.connect()
    try:
        con.execute("SET allowed_directories = ?", [[f"{folder}/"]])
        con.execute("SET enable_external_access = false")
        return con.execute(
            """
            SELECT d.station_id, s.stop_name, d.route_id, r.route_name, r.mode, d.direction_id,
                   h.heading,
                   d.dow, d.secs, d.boardable, d.serves_riders, count(DISTINCT d.trip_id) AS trips
            FROM read_parquet(?) AS d
            JOIN read_parquet(?) AS r ON r.route_id = d.route_id
            JOIN read_parquet(?) AS s ON s.station_id = d.station_id
            JOIN read_parquet(?) AS h ON h.station_id = d.station_id
             AND h.route_id = d.route_id AND h.direction_id = d.direction_id
            WHERE d.station_id IN (SELECT unnest(?::VARCHAR[]))
            GROUP BY ALL ORDER BY ALL""",
            [
                str(folder / "departures.parquet"),
                str(folder / "routes.parquet"),
                str(folder / "stops.parquet"),
                str(folder / "headings.parquet"),
                stations,
            ],
        ).fetchall()
    finally:
        con.close()


def _stop_rank(settings: Settings) -> Callable[[_Option], tuple]:
    if settings.stop_choice.value == "most_trips":
        return _Option.rank
    # Closest first. Stops equally far, or not measured, fall back to the busiest.
    return lambda o: (-(o.stop.distance_mi or 0.0), *o.rank())


def _pick(by_direction: Mapping[str, list[_Option]], settings: Settings) -> _Option | None:
    """The best stop in each direction, then the direction the settings ask for."""
    best = [
        max(usable, key=_stop_rank(settings))
        for options in by_direction.values()
        if (usable := [option for option in options if any(option.by_day)])
    ]
    if not best:
        return None
    choose = min if settings.direction_choice.value == "lower" else max
    return choose(best, key=lambda o: (o.rank()[:2], o.direction))


Schedules = Mapping[str, list[tuple]]


def read_schedules(stops: Iterable[NearbyStop], folders: Mapping[str, Path]) -> Schedules:
    """Reads each feed once, so that one site can be counted under several settings."""
    stations: dict[str, set[str]] = defaultdict(set)
    for stop in stops:
        if stop.feed not in folders:
            raise ValueError(f"feed not loaded: {stop.feed}")
        stations[stop.feed].add(stop.station_id)
    return {feed: _read(folders[feed], sorted(wanted)) for feed, wanted in stations.items()}


@dataclass(frozen=True)
class Tally:
    """The days that count for a set of routes, and the score they give."""

    weekday: int
    weekend_days: tuple[int, ...]
    empty_day: bool
    totals_by_day: tuple[int, ...]
    score: Score


def tally(
    trips: Sequence[tuple[str, tuple[int, ...]]], version: Version, rules: Rules, settings: Settings
) -> Tally:
    """Scores routes given as (mode, trips by day). The days are chosen for the whole site."""
    totals = tuple(sum(by_day[d] for _, by_day in trips) for d in range(7))
    weekday = min(WEEKDAYS, key=lambda d: totals[d])
    if rules.versions[version].weekend_basis == "average":
        weekend_days = tuple(WEEKEND)
    else:
        weekend_days = (max(WEEKEND, key=lambda d: totals[d]),)
    empty = (
        settings.average_weekend_needs_both_days.value
        and any(totals[d] for d in weekend_days)
        and not all(totals[d] for d in weekend_days)
    )
    routes = [
        RouteTrips(mode, by_day[weekday], 0 if empty else mean([by_day[d] for d in weekend_days]))
        for mode, by_day in trips
    ]
    return Tally(weekday, weekend_days, empty, totals, score(routes, version, rules, settings))


def count(
    stops: Iterable[NearbyStop],
    folders: Mapping[str, Path],
    feeds: Mapping[str, Feed],
    version: Version,
    rules: Rules,
    settings: Settings,
    schedules: Schedules | None = None,
) -> Result:
    stops = list(stops)
    if schedules is None:
        schedules = read_schedules(stops, folders)
    stations: dict[str, dict[str, NearbyStop]] = defaultdict(dict)
    for stop in stops:
        stations[stop.feed][stop.station_id] = stop

    rule = rules.versions[version]
    # (feed, route) -> direction -> stop -> option
    grouped: dict[tuple, dict[str, dict[str, _Option]]] = defaultdict(lambda: defaultdict(dict))
    excluded: dict[tuple, Excluded] = {}
    for feed_id, wanted in stations.items():
        feed = feeds[feed_id]
        for (
            station_id,
            stop_name,
            route_id,
            route_name,
            mode,
            direction,
            heading,
            day,
            secs,
            boardable,
            serves_riders,
            trips,
        ) in schedules[feed_id]:
            key, name, mode = _route_identity(route_id, route_name, mode, feed, settings)
            stop = wanted[station_id]
            limit = rules.distance_limits_mi[mode]
            too_far = stop.distance_mi is not None and stop.distance_mi > limit
            if too_far or not stop.reachable:
                excluded[feed_id, key, station_id] = Excluded(
                    feed_id,
                    feed.agency,
                    name,
                    mode,
                    station_id,
                    stop_name,
                    stop.distance_mi,
                    f"farther than {limit} mi" if stop.reachable else NO_ROUTE,
                )
                continue
            option = grouped[feed_id, key, name, mode][direction].setdefault(
                station_id, _Option(stop, direction, stop_name, heading, rule)
            )
            option.serves_riders |= serves_riders
            if boardable or (serves_riders and not settings.count_requires_boarding.value):
                option.times[day] += [secs] * trips
                option.drop_off_only[day] += 0 if boardable else trips

    counted: list[CountedRoute] = []
    for (feed_id, key, name, mode), directions in grouped.items():
        agency = feeds[feed_id].agency
        options = [o for by_stop in directions.values() for o in by_stop.values()]
        for option in options:
            if settings.collapse_identical_departures.value:
                option.times = {d: sorted(set(t)) for d, t in option.times.items()}

        def leave_out(
            option: _Option,
            reason: str,
            feed_id=feed_id,
            key=key,
            name=name,
            agency=agency,
            mode=mode,
        ) -> None:
            excluded.setdefault(
                (feed_id, key, option.stop.station_id),
                Excluded(
                    feed_id,
                    agency,
                    name,
                    mode,
                    option.stop.station_id,
                    option.stop_name,
                    option.stop.distance_mi,
                    reason,
                ),
            )

        paired = len({o.direction for o in options if o.serves_riders}) == 2
        if rule.requires_paired_service and not paired:
            for option in options:
                leave_out(option, "no service in both directions within the distance limit")
            continue
        picked = _pick({d: list(s.values()) for d, s in directions.items()}, settings)
        if picked is None:
            for option in options:
                leave_out(
                    option,
                    "riders cannot board here (drop-off only or last stop)"
                    if settings.count_requires_boarding.value
                    else "vehicles here do not pick up or drop off riders",
                )
            continue
        others = [
            max(s.values(), key=_stop_rank(settings))
            for d, s in directions.items()
            if d != picked.direction
        ]
        counted.append(
            CountedRoute(
                feed=feed_id,
                agency=agency,
                route=name,
                mode=mode,
                station_id=picked.stop.station_id,
                stop_name=picked.stop_name,
                direction_id=picked.direction,
                heading=picked.heading,
                distance_mi=picked.stop.distance_mi,
                by_day=picked.by_day,
                drop_off_only_by_day=tuple(picked.drop_off_only.get(d, 0) for d in range(7)),
                other_direction_by_day=others[0].by_day if others else None,
                other_heading=others[0].heading if others else None,
                departures={d: tuple(t) for d, t in sorted(picked.times.items())},
                choices=tuple(
                    Choice(
                        o.stop.station_id,
                        o.stop_name,
                        o.direction,
                        o.heading,
                        o.stop.distance_mi,
                        o.by_day,
                    )
                    for o in options
                    if any(o.by_day)
                ),
            )
        )
        for option in options:
            if option.stop.station_id != picked.stop.station_id:
                leave_out(option, f"route {name} is already counted at {picked.stop_name}")

    counted.sort(key=lambda r: (r.mode, r.agency, r.route))
    found = tally([(r.mode, r.by_day) for r in counted], version, rules, settings)
    return Result(
        version=version,
        weekday=found.weekday,
        weekend_days=found.weekend_days,
        weekend_has_empty_day=found.empty_day,
        totals_by_day=found.totals_by_day,
        routes=counted,
        excluded=sorted(excluded.values(), key=lambda e: (e.agency, e.route, e.stop_name)),
        score=found.score,
    )
