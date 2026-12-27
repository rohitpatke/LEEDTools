"""Every threshold in the brief, at one below, equal and one above."""

import pytest

from transit_points.config import load_rules, load_settings
from transit_points.scoring import RouteTrips, score

# Typed out again from the brief, so a typo in the rules file fails here.
BRIEF = {
    ("v4", "subway"): [(72, 40, 1), (144, 108, 3), (360, 216, 5)],
    ("v4", "commuter_rail"): [(24, 6, 1), (40, 8, 2), (60, 12, 3)],
    ("v4", "ferry"): [(24, 6, 1), (40, 8, 2), (60, 12, 3)],
    ("v4.1", "subway"): [(72, 30, 1), (100, 70, 2), (144, 108, 3), (250, 160, 4), (360, 216, 5)],
    ("v5", "subway"): [(72, 30, 1), (132, 78, 2), (160, 120, 3), (360, 216, 4)],
}
CASES = [
    (version, mode, weekday, weekend, points, tiers[i - 1][2] if i else 0)
    for (version, mode), tiers in BRIEF.items()
    for i, (weekday, weekend, points) in enumerate(tiers)
]


def points(version, *routes, **settings):
    trips = [RouteTrips(*r) for r in routes]
    return score(trips, version, load_rules(), load_settings().with_values(**settings))


def test_rules_file_has_exactly_the_tiers_in_the_brief():
    versions = load_rules().versions
    as_rows = {v: [(t.weekday, t.weekend, t.points) for t in r.tiers] for v, r in versions.items()}
    assert as_rows == {v: BRIEF[v, "subway"] for v in ("v4", "v4.1", "v5")}
    commuter = versions["v4"].commuter_only_tiers
    assert [(t.weekday, t.weekend, t.points) for t in commuter] == BRIEF["v4", "ferry"]


@pytest.mark.parametrize("off_weekday", [-1, 0, 1])
@pytest.mark.parametrize("off_weekend", [-1, 0, 1])
@pytest.mark.parametrize(("version", "mode", "weekday", "weekend", "earned", "below"), CASES)
def test_threshold_edges(version, mode, weekday, weekend, earned, below, off_weekday, off_weekend):
    result = points(version, (mode, weekday + off_weekday, weekend + off_weekend))
    both_met = off_weekday >= 0 and off_weekend >= 0
    assert result.points == (earned if both_met else below)


def test_every_threshold_is_marked_for_verification():
    rules = load_rules()
    for version, rule in rules.versions.items():
        for tier in [*rule.tiers, *(rule.commuter_only_tiers or [])]:
            assert tier.verify == (
                "verified by an external audit against USGBC's July 2026 edition, "
                "check governing addenda"
                if version == "v5"
                else "verify against the official USGBC rating system"
            )


def test_next_tier_shortfall():
    result = points("v5", ("bus", 100, 90))
    assert (result.points, result.next_tier.points) == (1, 2)
    assert (result.next_tier.weekday_needed, result.next_tier.weekend_needed) == (32, 0)


def test_top_tier_has_no_next_tier():
    assert points("v5", ("bus", 360, 216)).next_tier is None


def test_v4_commuter_table_needs_only_commuter_rail_or_ferry():
    assert points("v4", ("commuter_rail", 30, 5), ("ferry", 30, 7)).base_points == 3
    mixed = points("v4", ("commuter_rail", 59, 11), ("bus", 1, 1))
    assert (mixed.points, mixed.table) == (0, "main")


def test_v4_commuter_table_does_not_exist_in_later_versions():
    assert points("v4.1", ("commuter_rail", 60, 12)).points == 0
    assert points("v5", ("ferry", 60, 12)).points == 0


def test_v4_commuter_only_site_has_three_base_points_unless_configured():
    busy = ("commuter_rail", 400, 300)
    capped = points("v4", busy)
    assert (capped.points, capped.max_points) == (3, 5)
    # The extra point is capped by the credit maximum, not by this table.
    assert points("v4", ("ferry", 36, 7), ("ferry", 36, 7)).points == 4
    assert points("v4", busy, commuter_only_table_is_exclusive=False).points == 5


def test_staten_island_railway_setting():
    train = ("rapid_rail", 60, 12)
    assert points("v4", train).points == 0
    assert points("v4", train, staten_island_railway_is_commuter_rail=True).points == 3


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        # The site's own totals are 100/60, so 60% is exactly 60 and 36.
        ((59, 35), (41, 25), 2),
        ((60, 36), (40, 24), 2),
        ((61, 36), (39, 24), 1),
        ((60, 37), (40, 23), 1),
        # 200/120, the next tier. 60% is 120 and 72.
        ((120, 72), (80, 48), 4),
        ((121, 72), (79, 48), 3),
        ((120, 73), (80, 47), 3),
    ],
)
def test_v4_diversity_bonus_edges(first, second, expected):
    assert points("v4", ("bus", *first), ("bus", *second)).points == expected


def test_v4_bonus_never_exceeds_the_maximum():
    result = points("v4", *[("bus", 200, 120)] * 3)
    assert (result.points, result.bonus_points, result.max_points) == (5, 0, 5)


def test_v4_bonus_needs_two_routes_and_a_tier():
    assert points("v4", ("bus", 72, 40)).points == 1
    assert points("v4", ("bus", 30, 10), ("bus", 30, 10)).points == 0


@pytest.mark.parametrize("version", ["v4.1", "v5"])
def test_no_bonus_after_v4(version):
    assert points(version, ("bus", 40, 20), ("bus", 40, 20)).points == 1


def test_no_routes_scores_zero():
    assert points("v4").points == 0
