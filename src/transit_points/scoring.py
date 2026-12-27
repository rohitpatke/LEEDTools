"""Turns weekday and weekend trip totals into points. All numbers come from the rules file."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .config import Rules, Settings, Tier, Version


@dataclass(frozen=True)
class RouteTrips:
    """Counted trips for one route on the site's chosen weekday and weekend day."""

    mode: str
    weekday: int
    weekend: int


@dataclass(frozen=True)
class NextTier:
    points: int
    weekday_required: int
    weekend_required: int
    weekday_needed: int
    weekend_needed: int


@dataclass(frozen=True)
class Score:
    points: int
    max_points: int
    base_points: int
    bonus_points: int
    table: str
    weekday: int
    weekend: int
    tier: Tier | None
    next_tier: NextTier | None


def is_commuter(mode: str, settings: Settings) -> bool:
    if mode == "rapid_rail":
        return settings.staten_island_railway_is_commuter_rail.value is True
    return mode in ("commuter_rail", "ferry")


def highest_tier(tiers: Sequence[Tier], weekday: int, weekend: int) -> Tier | None:
    """The best tier where BOTH the weekday and weekend minimums are met."""
    met = [t for t in tiers if weekday >= t.weekday and weekend >= t.weekend]
    return max(met, key=lambda t: t.points, default=None)


def score(
    routes: Sequence[RouteTrips], version: Version, rules: Rules, settings: Settings
) -> Score:
    rule = rules.versions[version]
    weekday = sum(r.weekday for r in routes)
    weekend = sum(r.weekend for r in routes)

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
    table_top = tiers[-1].points

    bonus = 0
    rb = rule.route_diversity_bonus
    if rb and tier and len(routes) >= rb.min_routes:
        share = rb.max_share_of_required_level
        weekday_ok = all(r.weekday <= share * tier.weekday for r in routes)
        weekend_ok = all(r.weekend <= share * tier.weekend for r in routes)
        both = settings.bonus_requires_weekday_and_weekend.value
        if (weekday_ok and weekend_ok) if both else (weekday_ok or weekend_ok):
            bonus = min(rb.points, table_top - base)

    following = next((t for t in tiers if t.points > base), None)
    next_tier = following and NextTier(
        points=following.points,
        weekday_required=following.weekday,
        weekend_required=following.weekend,
        weekday_needed=max(0, following.weekday - weekday),
        weekend_needed=max(0, following.weekend - weekend),
    )
    return Score(
        points=base + bonus,
        max_points=rule.tiers[-1].points,
        base_points=base,
        bonus_points=bonus,
        table=table,
        weekday=weekday,
        weekend=weekend,
        tier=tier,
        next_tier=next_tier,
    )
