"""What a reviewer needs beside the score: gaps, close calls, the extra point and a checklist."""

from __future__ import annotations

from collections.abc import Collection, Sequence

import shapely

from .choices import Alternative, Range
from .config import Circle, Classification, Feeds, Rules, Settings, VersionRules
from .counter import CountedRoute, Result
from .geo import MILE_M, haversine_m
from .scoring import Score
from .walk import Point

FT_PER_M = 3.28084


def percent(share: float) -> str:
    return f"{share * 100:.1f}%"


def _near(entrances: Sequence[Point], circles: list[Circle]) -> list[str]:
    return [
        c.place
        for c in circles
        if any(haversine_m(*e, c.lat, c.lon) <= c.miles * MILE_M for e in entrances)
    ]


def _times(n: float) -> str:
    return f"{n:,}"


def completeness(
    entrances: Sequence[Point],
    feeds: Feeds,
    loaded: Collection[str],
    result: Result,
    rule: VersionRules,
) -> dict:
    """Which known services are missing, and whether any of them may run near this site."""
    missing = []
    for feed_id, feed in feeds.feeds.items():
        if feed_id not in loaded:
            places = _near(entrances, feed.near) if feed.near else ["this site"]
            missing.append({"name": feed.agency, "why": "its schedule is missing", "near": places})
    for other in feeds.not_loaded:
        places = _near(entrances, other.near)
        if other.inside:
            outline = shapely.Polygon(other.inside.outline)
            if any(shapely.contains_xy(outline, *e) for e in entrances):
                places.append(other.inside.name)
        missing.append({"name": other.name, "why": other.why, "near": places})
    gaps = [m for m in missing if m["near"]]
    return {
        "status": "incomplete" if gaps else "no_known_gaps",
        "summary": (
            "Incomplete, not a final answer. Service that may run near this site is not counted: "
            + "; ".join(f"{m['name']} (near {' and '.join(m['near'])})" for m in gaps)
            + "."
            if gaps
            else "No known gaps near this site. That is not proof that every service was found, "
            "so check local transit maps for anything missing. Services that are never counted are "
            "listed with the warnings."
        ),
        "effect": _effect(result.score, rule) if gaps else None,
        "missing": missing,
    }


def _effect(score: Score, rule: VersionRules) -> str:
    if score.base_points == score.max_points:
        return (
            "The site already has the most points this estimate can give, so more trips would "
            "not raise the score."
        )
    if rule.route_diversity_bonus:
        return (
            "Counting it would add trips and could raise the score. Under v4 it could also change "
            "which table applies or remove the extra point."
        )
    return "Counting it would add trips, so the true score could be higher but not lower."


def shares(score: Score, weekday: float, weekend: float) -> dict:
    return {
        "weekday": round(weekday / score.weekday, 4) if score.weekday else 0,
        "weekend": round(weekend / score.weekend, 4) if score.weekend else 0,
    }


def extra_point(score: Score, rule: VersionRules, settings: Settings) -> str | None:
    """Why the v4 extra point was or was not given, in one or two sentences."""
    bonus = rule.route_diversity_bonus
    if not bonus:
        return None
    if not score.tier:
        return "The extra point for several routes needs at least the first tier."
    if not score.diversity:
        return "No extra point, because fewer than two routes serve the site."
    d = score.diversity
    facts = (
        f"The busiest route supplies {percent(d.weekday_share)} of weekday trips and "
        f"{percent(d.weekend_share)} of weekend trips. The limit is {d.limit:.0%} of the site's "
        "own trips."
    )
    if not d.met:
        return f"No extra point. {facts}"
    if not score.bonus_points:
        return f"The extra point cannot be added, because the credit is at its maximum. {facts}"
    return f"Includes 1 extra point for several routes. {facts}"


def _alternative(found: Alternative) -> dict:
    return {
        "points": found.tally.score.points,
        "bonus_points": found.tally.score.bonus_points,
        "weekday_trips": found.tally.score.weekday,
        "weekend_trips": found.tally.score.weekend,
        "changes": [
            {
                "agency": r.agency,
                "route": r.route,
                "mode": r.mode,
                "stop": c.stop_name,
                "direction": c.heading,
                "walk_mi": None if c.distance_mi is None else round(c.distance_mi, 3),
            }
            for r, c in found.changes
        ],
    }


def score_choices(result: Result, found: Range) -> dict:
    """How the score moves with the stop and direction a team picks for each route."""
    low, high = found.lowest.tally.score.points, found.best.tally.score.points
    looked = (
        "Every eligible combination was scored."
        if found.every_combination
        else "There are too many combinations to score them all, so these are the lowest and "
        "highest found."
    )
    if low == high:
        summary = f"No other eligible stop or direction was found that changes the score. {looked}"
    else:
        summary = (
            f"Other eligible stops and directions give from {low} to {high} points. This estimate "
            f"gives {result.score.points}. {looked}"
        )
    return {
        "summary": summary,
        "lowest": _alternative(found.lowest),
        "best": _alternative(found.best),
    }


def classification(item: Classification, result: Result, other: Result) -> dict | None:
    """A service whose LEED type is a judgment, if the other reading would change anything here."""
    now, then = result.score, other.score
    if (now.points, now.weekday, now.weekend) == (then.points, then.weekday, then.weekend):
        return None
    changes = now.points != then.points
    effect = (
        f"the score would be {then.points} instead of {now.points}"
        if changes
        else f"the score would still be {now.points}"
    )
    return {
        "service": item.service,
        "changes_points": changes,
        "text": (
            f"{item.service} is counted as {item.used}. If it were {item.other}, {effect}, with "
            f"{_times(then.weekday)} weekday and {_times(then.weekend)} weekend trips. "
            f"{item.basis}"
        ),
    }


def walk_checks(
    route: CountedRoute, limit_mi: float, end_hop_m: float, exact_end: bool, places
) -> list[str]:
    """Reasons to measure this walk on site before relying on it."""
    m, notes = places.measuring, []
    if limit_mi - route.distance_mi <= m.close_call_mi:
        notes.append(f"Close to the {limit_mi:g} mile limit.")
    if end_hop_m >= m.long_hop_m:
        notes.append(
            f"The last {end_hop_m * FT_PER_M:.0f} feet is a straight line, not a mapped path."
        )
    if not exact_end:
        notes.append("Ends at the agency's map point, not a station entrance.")
    return notes


def checklist(report: dict, rules: Rules) -> list[dict]:
    """What a LEED submission needs, and which parts this report already covers."""
    walks = [r["route"] for r in report["routes"] if r["checks"]]
    gaps = report["completeness"]["status"] == "incomplete"
    return [
        {"done": True, "text": "Map of the site, walking routes and stops."},
        {"done": True, "text": "Trips by route, stop, direction and day, with departure times."},
        {
            "done": report["site"]["entrance_confirmed"],
            "text": "Functional entrance confirmed as the start of every walk."
            if len(report["site"]["entrances"]) == 1
            else "Functional entrances confirmed as the starts of every walk.",
        },
        {
            "done": False,
            "text": "Missing services near the site added by hand from their own timetables, and "
            "the list of nearby transit checked for anything else."
            if gaps
            else "List of nearby transit checked for services this app does not know about.",
        },
        {
            "done": not walks,
            "text": "No walk was flagged for checking on site."
            if not walks
            else f"Flagged walks checked on site: {', '.join(walks)}.",
        },
        *(
            [
                {
                    "done": False,
                    "text": "LEED type agreed for: "
                    + ", ".join(c["service"] for c in report["classifications"])
                    + ".",
                }
            ]
            if report["classifications"]
            else []
        ),
        {"done": False, "text": "Agency timetables saved for the days counted."},
        {
            "done": False,
            "text": "Rating system edition and addenda recorded for the project's registration.",
        },
        {
            "done": False,
            "text": f"Thresholds and method checked: {rules.verify_note}, with current addenda.",
        },
    ]
