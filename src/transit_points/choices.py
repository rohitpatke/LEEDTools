"""The range of scores that other stop and direction choices would give.

LEED counts one stop and one direction per route. Which ones a team picks can move the score either
way: more trips can reach a higher tier, but under v4 fewer trips on the busiest route can earn the
extra point. So the trips and the extra point are always scored together.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from math import prod

from .config import Rules, Settings
from .counter import Choice, CountedRoute, Result, Tally, tally

TRY_ALL = 3000  # up to this many combinations, every one is scored
MAX_PASSES = 4


@dataclass(frozen=True)
class Alternative:
    tally: Tally
    changes: list[tuple[CountedRoute, Choice]]  # only the routes counted differently


@dataclass(frozen=True)
class Range:
    lowest: Alternative
    best: Alternative
    every_combination: bool


def score_range(result: Result, rules: Rules, settings: Settings) -> Range:
    routes = result.routes
    # Two choices with the same trips give the same score, so only one of them is tried.
    options = [list(dict.fromkeys([r.by_day, *(c.by_day for c in r.choices)])) for r in routes]
    current = [r.by_day for r in routes]

    def run(picked) -> Tally:
        trips = [(r.mode, by_day) for r, by_day in zip(routes, picked, strict=True)]
        return tally(trips, result.version, rules, settings)

    def progress(found: Tally) -> float:
        """How near the next tier is, to guide the search between equal scores."""
        following = found.score.next_tier
        if not following:
            return 1.0
        return min(1, found.score.weekday / following.weekday_required) + min(
            1, found.score.weekend / following.weekend_required
        )

    def climb(start: list, sign: int) -> list:
        """Changes one route at a time for as long as that helps."""
        picked, value = list(start), None
        for _ in range(MAX_PASSES):
            before = list(picked)
            for i, choices in enumerate(options):
                for choice in choices:
                    trial = [*picked[:i], choice, *picked[i + 1 :]]
                    found = run(trial)
                    worth = sign * found.score.points, sign * progress(found)
                    if value is None or worth > value:
                        picked, value = trial, worth
            if picked == before:
                break
        return picked

    def finish(picked: list) -> Alternative:
        """Goes back to the counted choice wherever that keeps the same points."""
        points = run(picked).score.points
        for i, by_day in enumerate(current):
            trial = [*picked[:i], by_day, *picked[i + 1 :]]
            if run(trial).score.points == points:
                picked = trial
        changes = [
            (r, next(c for c in r.choices if c.by_day == by_day))
            for r, by_day in zip(routes, picked, strict=True)
            if by_day != r.by_day
        ]
        return Alternative(run(picked), changes)

    every = prod(len(o) for o in options) <= TRY_ALL
    ends = []
    for sign in (-1, 1):
        if every:
            tried = product(*options)
        else:
            by_size = [sorted(o, key=lambda d: (min(d[:5]), sum(d[5:]))) for o in options]
            extreme = [o[-1 if sign > 0 else 0] for o in by_size]
            tried = [current, climb(current, sign), climb(extreme, sign)]
        # The first of equals wins, and the counted choices are always tried first.
        found = max(tried, key=lambda picked: sign * run(picked).score.points)
        ends.append(finish(list(found)))
    return Range(ends[0], ends[1], every)
