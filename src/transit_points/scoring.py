"""Turns weekday and weekend trip totals into points. All numbers come from the rules file."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

from .config import Rules, Settings, Tier, Version


@dataclass(frozen=True)
class RouteTrips:
    """Counted trips for one route. A v4 weekend average can end in a half."""

    mode: str
    weekday: int
    weekend: float


@dataclass(frozen=True)
class NextTier:
    points: int
    weekday_required: int
    weekend_required: int
    weekday_needed: int
    weekend_needed: float


@dataclass(frozen=True)
class Diversity:
    """The v4 extra point: the largest share of the site's trips that one route supplies."""

    limit: float
    weekday_share: float
    weekend_share: float
    met: bool


@dataclass(frozen=True)
class Score:
    points: int
    max_points: int
    base_points: int
    bonus_points: int
    table: str
    weekday: int
    weekend: float
    tier: Tier | None
    next_tier: NextTier | None
    diversity: Diversity | None


def tidy(n: float) -> float:
    """Whole numbers as int, so 40.0 is never shown where 40 is meant."""
    return int(n) if n == int(n) else n


def is_commuter(mode: str, settings: Settings) -> bool:
    if mode == "rapid_rail":
        return settings.staten_island_railway_is_commuter_rail.value is True
    return mode in ("commuter_rail", "ferry")


def highest_tier(tiers: Sequence[Tier], weekday: int, weekend: float) -> Tier | None:
    """The best tier where BOTH the weekday and weekend minimums are met."""
    met = [t for t in tiers if weekday >= t.weekday and weekend >= t.weekend]
    return max(met, key=lambda t: t.points, default=None)


def score(
    routes: Sequence[RouteTrips], version: Version, rules: Rules, settings: Settings
) -> Score:
    rule = rules.versions[version]
    weekday = sum(r.weekday for r in routes)
    weekend = tidy(sum(r.weekend for r in routes))

    tiers, table = rule.tiers, "main"
    commuter_only = bool(routes) and all(is_commuter(r.mode, settings) for r in routes)
    if commuter_only and rule.commuter_only_tiers:
        commuter = highest_tier(rule.commuter_only_tiers, weekday, weekend)
        main = highest_tier(rule.tiers, weekday, weekend)
        main_is_better = (main.points if main else 0) > (commuter.points if commuter else 0)
        if settings.commuter_only_table_is_exclusive.value or not main_is_better:
            tiers, table = rule.commuter_only_tiers, "commuter_rail_or_ferry_only"

    tier = highest_tier(tiers, weekday, weekend)
    base = tier.points if tier else 0
    max_points = rule.tiers[-1].points

    bonus, diversity = 0, None
    rb = rule.route_diversity_bonus
    if rb and tier and len(routes) >= rb.min_routes:
        # Shares are of the site's own totals. Fractions keep "exactly 60%" exact.
        limit = Fraction(str(rb.max_share_of_documented_trips))
        weekday_share = Fraction(max(r.weekday for r in routes)) / Fraction(weekday)
        weekend_share = Fraction(max(r.weekend for r in routes)) / Fraction(weekend)
        within = [share <= limit for share in (weekday_share, weekend_share)]
        met = all(within) if settings.bonus_requires_weekday_and_weekend.value else any(within)
        diversity = Diversity(float(limit), float(weekday_share), float(weekend_share), met)
        if met:
            bonus = min(rb.points, max_points - base)

    following = next((t for t in tiers if t.points > base), None)
    next_tier = following and NextTier(
        points=following.points,
        weekday_required=following.weekday,
        weekend_required=following.weekend,
        weekday_needed=max(0, following.weekday - weekday),
        weekend_needed=tidy(max(0, following.weekend - weekend)),
    )
    return Score(
        points=base + bonus,
        max_points=max_points,
        base_points=base,
        bonus_points=bonus,
        table=table,
        weekday=weekday,
        weekend=weekend,
        tier=tier,
        next_tier=next_tier,
        diversity=diversity,
    )
