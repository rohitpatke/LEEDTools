"""What a reviewer needs beside the score: gaps, close calls, the extra point and a checklist."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence

import shapely

from .choices import Alternative, Range
from .config import Classification, Feed, Feeds, NotLoaded, Rules, Settings, VersionRules
from .counter import CountedRoute, Result
from .geo import MILE_M, haversine_m
from .scoring import Score
from .walk import Point

FT_PER_M = 3.28084


def percent(share: float) -> str:
    return f"{share * 100:.1f}%"


def _near(entrances: Sequence[Point], service: Feed | NotLoaded) -> list[str]:
    return [
        c.place
        for c in service.near
        if any(haversine_m(*e, c.lat, c.lon) <= c.miles * MILE_M for e in entrances)
    ] + [
        area.name
        for area in service.inside
        if any(shapely.contains_xy(shapely.Polygon(area.outline), *e) for e in entrances)
    ]


def _times(n: float) -> str:
    return f"{n:,}"


def completeness(
    entrances: Sequence[Point],
    feeds: Feeds,
    loaded: Collection[str],
    refused: Mapping[str, str],
    checked: bool,
    result: Result,
    rule: VersionRules,
) -> dict:
    """Which known services are missing, and whether any of them may run near this site.

    The app can only know about the services in feeds.yaml. So a result is called complete only
    when a person says they compared it with local transit maps, and never while a service that is
    known to be missing may run nearby.
    """
    missing = []
    for feed_id, feed in feeds.feeds.items():
        if feed_id not in loaded:
            anywhere = not feed.near and not feed.inside
            places = ["this site"] if anywhere else _near(entrances, feed)
            why = refused.get(feed_id, "its schedule is missing")
            missing.append({"name": feed.agency, "why": why, "near": places})
    for other in feeds.not_loaded:
        places = _near(entrances, other)
        missing.append({"name": other.name, "why": other.why, "near": places})
    gaps = [m for m in missing if m["near"]]
    if gaps:
        status, label = "known_missing_service", "Known missing service"
        summary = (
            "Incomplete, not a final answer. Service that may run near this site is not counted: "
            + "; ".join(f"{m['name']} (near {' and '.join(m['near'])})" for m in gaps)
            + "."
        )
    elif checked:
        status, label = "verified_complete", "Verified complete by a person"
        summary = (
            "Whoever made this estimate confirmed that they compared nearby transit with local "
            "transit maps and found nothing missing. The app cannot check that itself."
        )
    else:
        status, label = "coverage_not_verified", "Coverage not verified"
        summary = (
            "No missing service is known near this site, but nobody has compared the list with "
            "local transit maps."
        )
    return {
        "status": status,
        "label": label,
        "summary": summary,
        "checked_by_person": checked,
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
        else "There are too many combinations to score them all, so a lower or higher score that "
        "was not found is possible."
    )
    if low == high:
        summary = (
            "No other eligible stop or direction changes the score."
            if found.every_combination
            else "The search found no other eligible stop or direction that changes the score."
        ) + f" {looked}"
    elif not found.every_combination:
        summary = (
            f"The search found eligible stops and directions that give from {low} to {high} "
            f"points. This estimate gives {result.score.points}. {looked}"
        )
    else:
        summary = (
            f"Other eligible stops and directions give from {low} to {high} points. This estimate "
            f"gives {result.score.points}. {looked}"
        )
    return {
        "summary": summary,
        "every_combination": found.every_combination,
        "lowest": _alternative(found.lowest),
        "best": _alternative(found.best),
    }


def zero_day(result: Result, stricter: Result) -> dict | None:
    """v4 with trips on only one weekend day: the published method beside a stricter reading."""
    if len(result.weekend_days) == 1 or result.weekend_has_empty_day:
        return None
    trips = [result.totals_by_day[d] for d in result.weekend_days]
    if all(trips) or not any(trips):
        return None
    now, then = result.score, stricter.score
    changes = now.points != then.points
    empty = "Saturday" if not trips[0] else "Sunday"
    return {
        "changes_points": changes,
        "published_points": now.points,
        "stricter_points": then.points,
        "text": (
            f"This site has no {empty} trips. LEED v4 BD+C guidance averages the two days, which "
            f"gives {_times(now.weekend)} weekend trips and {_points(now.points)}. An alternative "
            "interpretation, which is not a BD+C requirement, needs trips on both days. It comes "
            "from USGBC's Neighborhood Development guide and gives "
            f"{_points(then.points)}. "
            + (
                "Because the points differ, ask GBCI to confirm the method in writing, and keep "
                "the answer with this report."
                if changes
                else "The points are the same either way."
            )
        ),
    }


def _points(n: int) -> str:
    return f"{n} point" if n == 1 else f"{n} points"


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


def checklist(report: dict, rules: Rules, rule: VersionRules) -> list[dict]:
    """What a LEED submission needs, and which parts this report already covers.

    Some items stay open whatever the app knows, because only the project team can close them. So
    no result can ever show a finished list or call itself verified.
    """
    walks = [r["route"] for r in report["routes"] if r["checks"]]
    coverage = report["completeness"]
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
            "done": coverage["checked_by_person"],
            "text": "Nearby transit compared with local transit maps.",
        },
        *(
            [
                {
                    "done": False,
                    "text": "Missing services near the site added by hand from their own "
                    "timetables.",
                }
            ]
            if coverage["status"] == "known_missing_service"
            else []
        ),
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
        *(
            [{"done": False, "text": "Written GBCI answer on averaging a day with no trips."}]
            if report["zero_day"] and report["zero_day"]["changes_points"]
            else []
        ),
        {"done": False, "text": "Agency timetables saved for the days counted."},
        {
            "done": False,
            "text": "Rating system edition and addenda recorded for the project's registration.",
        },
        *(
            [
                {
                    "done": True,
                    "text": "Thresholds verified against USGBC's July 2026 edition by "
                    "an external audit.",
                },
                {
                    "done": False,
                    "text": "Project-level compliance checked against the governing "
                    "edition and its addenda.",
                },
            ]
            if rule.threshold_note
            else [
                {
                    "done": False,
                    "text": f"Thresholds and method checked: {rules.verify_note}, with current "
                    "addenda.",
                }
            ]
        ),
    ]


def standing(items: list[dict]) -> str:
    still = sum(not item["done"] for item in items)
    return (
        f"Preliminary estimate, not LEED-verified. {still} of {len(items)} checks for a LEED "
        "submission are still to do."
    )
