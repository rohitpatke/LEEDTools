"""Loads and checks the YAML configuration."""

from __future__ import annotations

import json
from datetime import date
from functools import cache
from importlib.resources import files
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

Version = Literal["v4", "v4.1", "v5"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Tier(Strict):
    weekday: int = Field(gt=0)
    weekend: int = Field(gt=0)
    points: int = Field(gt=0)
    verify: str = Field(min_length=1)


class Bonus(Strict):
    points: int
    min_routes: int
    max_share_of_documented_trips: float
    verify: str = Field(min_length=1)


class Reference(Strict):
    title: str
    url: str | None = None


class VersionRules(Strict):
    label: str
    credit: str
    credit_max_points: int
    scope: str
    requires_paired_service: bool
    weekend_basis: Literal["average", "highest"]
    day_note: str
    threshold_note: str | None = None  # who checked the tiers, where that is known
    not_evaluated: list[str]
    references: list[Reference] = Field(min_length=1)
    tiers: list[Tier] = Field(min_length=1)
    commuter_only_tiers: list[Tier] | None = None
    route_diversity_bonus: Bonus | None = None

    @model_validator(mode="after")
    def tiers_increase(self) -> VersionRules:
        for table in (self.tiers, self.commuter_only_tiers or []):
            for low, high in zip(table, table[1:], strict=False):
                if not (
                    low.weekday < high.weekday
                    and low.weekend < high.weekend
                    and low.points < high.points
                ):
                    raise ValueError("tiers must increase")
        return self


class Rules(Strict):
    rules_version: str
    verify_note: str
    distance_limits_mi: dict[str, float]
    versions: dict[Version, VersionRules]


class Limits(Strict):
    max_download_mb: int
    max_unzipped_mb: int
    max_file_mb: int
    connect_timeout_s: float
    read_timeout_s: float
    total_timeout_s: float
    min_trips_vs_last_good: float
    max_day_deviation: float


class Circle(Strict):
    place: str
    lat: float
    lon: float
    miles: float


class Outline(Strict):
    name: str
    outline: list[tuple[float, float]] = Field(min_length=3)


class Terms(Strict):
    """What a source allows. See the top of feeds.yaml."""

    url: str | None
    version: str
    reviewed: date | None  # when they were last read. None keeps the feed off.
    acceptance: Literal["by_download", "operator", "none_found"]
    commercial_use: Literal["not_restricted", "not_stated", "restricted"]
    summary: str


class Feed(Strict):
    agency: str
    url: str
    terms: Terms
    route_types: dict[str, str]
    express_variants: dict[str, str] = {}
    sbs_suffix: str | None = None
    note: str | None = None
    merge_same_name_stops: bool = False
    walks_need_checking: bool = False  # the feed's points are not station entrances
    near: list[Circle] = []
    inside: list[Outline] = []


class NotLoaded(Strict):
    name: str
    why: str
    terms: Terms | None = None
    near: list[Circle] = []
    inside: list[Outline] = []


class Feeds(Strict):
    limits: Limits
    allowed_hosts: dict[str, list[Literal["http", "https"]]]
    feeds: dict[str, Feed]
    not_loaded: list[NotLoaded]


class Osm(Strict):
    url: str
    max_download_mb: int
    boundary_relation: int
    buffer_mi: float
    max_segment_m: float
    min_component_nodes: int
    excluded_highways: frozenset[str]
    excluded_unless_foot: frozenset[str]
    walkable_foot: frozenset[str]


class Entrances(Strict):
    url: str
    stations_url: str
    feed: str
    max_download_mb: int
    min_rows: int


class Tiles(Strict):
    url: str
    max_download_mb: int
    max_unzipped_mb: int


class Geosearch(Strict):
    base_url: str
    timeout_s: float
    max_response_kb: int


class Measuring(Strict):
    search_mi: float
    walk_limit_mi: float
    max_snap_m: float
    max_pin_move_mi: float
    max_entrances: int
    close_call_mi: float
    long_hop_m: float


class Places(Strict):
    allowed_hosts: dict[str, list[Literal["http", "https"]]]
    osm: Osm
    entrances: Entrances
    tiles: Tiles
    geosearch: Geosearch
    measuring: Measuring


class Setting(Strict):
    value: bool | str
    options: list[bool | str]
    why: str

    @model_validator(mode="after")
    def value_is_an_option(self) -> Setting:
        if self.value not in self.options:
            raise ValueError(f"{self.value!r} is not one of {self.options}")
        return self


class Classification(Strict):
    setting: str
    alternative: bool | str
    service: str
    used: str
    other: str
    basis: str


class Settings(Strict):
    stop_choice: Setting
    direction_choice: Setting
    merge_sbs_with_local: Setting
    merge_express_variants: Setting
    sbs_mode: Setting
    staten_island_railway_is_commuter_rail: Setting
    roosevelt_island_tram_is_rail: Setting
    commuter_only_table_is_exclusive: Setting
    collapse_identical_departures: Setting
    count_requires_boarding: Setting
    average_weekend_needs_both_days: Setting
    bonus_requires_weekday_and_weekend: Setting
    station_entrances: Setting

    def with_values(self, **values: bool | str) -> Settings:
        """A copy with some values changed, checked against the allowed options."""
        data = self.model_dump()
        for name, value in values.items():
            if name not in data:
                raise ValueError(f"unknown setting: {name}")
            data[name]["value"] = value
        return Settings.model_validate(data)


def _read(name: str):
    return yaml.safe_load(files(__package__).joinpath(name).read_text("utf-8"))


@cache
def load_rules() -> Rules:
    return Rules.model_validate(_read("leed_rules.yaml"))


@cache
def load_settings() -> Settings:
    return Settings.model_validate(_read("settings.yaml"))


@cache
def load_classifications() -> list[Classification]:
    return [Classification.model_validate(c) for c in _read("classifications.yaml")]


@cache
def load_feeds() -> Feeds:
    return Feeds.model_validate(_read("feeds.yaml"))


@cache
def load_places() -> Places:
    return Places.model_validate(_read("places.yaml"))


@cache
def load_modes() -> dict[str, dict[str, str]]:
    """Names and icons of the transport types, shared with the web page."""
    return json.loads(files(__package__).joinpath("modes.json").read_text("utf-8"))
