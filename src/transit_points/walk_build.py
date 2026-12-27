"""Turns an OpenStreetMap extract into a compact walking network and the city boundary."""

from __future__ import annotations

from array import array
from pathlib import Path

import numpy as np
import osmium
import shapely
from osmium import osm
from scipy.sparse import coo_array
from scipy.sparse.csgraph import connected_components

from .config import Osm
from .geo import MILE_M, haversine_m
from .slot import InvalidData

FORMAT = 1
MIN_NODES = 1000


class InvalidMap(InvalidData):
    pass


def is_walkable(tags, rules: Osm) -> bool:
    """OSMnx's walk filter, plus: no highways built for cars unless tagged for walking."""
    kind = tags.get("highway")
    foot = tags.get("foot")
    welcome = foot in rules.walkable_foot
    if kind is None or kind in rules.excluded_highways or tags.get("area") == "yes":
        return False
    if foot in ("no", "private") or tags.get("service") == "private":
        return False
    if tags.get("access") in ("private", "no") and not welcome:
        return False
    if kind in rules.excluded_unless_foot and not welcome:
        return tags.get("sidewalk") in ("both", "left", "right", "yes")
    # The sidewalk is drawn as its own way, so walking happens there.
    sides = ("sidewalk", "sidewalk:both", "sidewalk:left", "sidewalk:right")
    return not any(tags.get(side) == "separate" for side in sides)


def _read_boundary(source: Path, relation: int) -> shapely.Geometry:
    parts = []
    wkb = osmium.geom.WKBFactory()
    files = osmium.FileProcessor(str(source)).with_areas(osmium.filter.IdFilter([relation]))
    for item in files.with_filter(osmium.filter.EntityFilter(osm.AREA)):
        if not item.from_way() and item.orig_id() == relation:
            parts.append(shapely.from_wkb(bytes.fromhex(wkb.create_multipolygon(item))))
    if not parts:
        raise InvalidMap("the city boundary is not in the extract")
    return shapely.unary_union(parts)


def _read_ways(source: Path, rules: Osm):
    """Every consecutive pair of nodes along a walkable way, as OSM node ids, plus locations."""
    a, b = array("q"), array("q")
    ids, lats, lons = array("q"), array("d"), array("d")
    ways = (
        osmium.FileProcessor(str(source), osm.NODE | osm.WAY)
        .with_locations()
        .with_filter(osmium.filter.EntityFilter(osm.WAY))
        .with_filter(osmium.filter.KeyFilter("highway"))
    )
    for way in ways:
        if not is_walkable(way.tags, rules):
            continue
        previous = None
        for node in way.nodes:
            if not node.location.valid():
                previous = None
                continue
            ids.append(node.ref)
            lats.append(node.lat)
            lons.append(node.lon)
            if previous is not None and previous != node.ref:
                a.append(previous)
                b.append(node.ref)
            previous = node.ref
    return tuple(np.array(x) for x in (a, b, ids, lats, lons))


def _split_long(lat, lon, u, v, limit_m: float):
    """Cut segments so none is longer than limit_m. The total length does not change."""
    length = haversine_m(lat[u], lon[u], lat[v], lon[v])
    pieces = np.maximum(1, np.ceil(length / limit_m)).astype(np.int64)
    segment = np.repeat(np.arange(len(u)), pieces)
    step = np.arange(len(segment)) - np.repeat(np.cumsum(pieces) - pieces, pieces)
    inner = step < pieces[segment] - 1
    new_ids = np.full(len(segment), -1, dtype=np.int64)
    new_ids[inner] = len(lat) + np.arange(inner.sum())
    f = (step[inner] + 1) / pieces[segment[inner]]
    s = segment[inner]
    lat2 = np.concatenate([lat, lat[u[s]] + f * (lat[v[s]] - lat[u[s]])])
    lon2 = np.concatenate([lon, lon[u[s]] + f * (lon[v[s]] - lon[u[s]])])
    ends = np.where(inner, new_ids, v[segment])
    starts = np.where(step == 0, u[segment], np.roll(ends, 1))
    return lat2, lon2, starts, ends


def build_network(source: Path, rules: Osm, out: Path) -> dict:
    """Write walk.npz and boundary.wkb into out, and return a summary."""
    try:
        boundary = _read_boundary(source, rules.boundary_relation)
        a, b, ids, lats, lons = _read_ways(source, rules)
    except RuntimeError as error:  # how osmium reports a damaged file
        raise InvalidMap(f"the map file could not be read: {error}") from error
    if not len(a):
        raise InvalidMap("the map has no walkable paths")

    ids, first = np.unique(ids, return_index=True)
    lat, lon = lats[first], lons[first]
    u, v = np.searchsorted(ids, a), np.searchsorted(ids, b)

    near_city = shapely.buffer(boundary, rules.buffer_mi * MILE_M / 84_000)  # degrees, generous
    shapely.prepare(near_city)
    keep_node = shapely.contains_xy(near_city, lon, lat)
    keep = keep_node[u] & keep_node[v]
    pairs = np.unique(np.sort(np.column_stack([u[keep], v[keep]]), axis=1), axis=0)
    u, v = pairs[:, 0], pairs[:, 1]

    graph = coo_array((np.ones(len(u), dtype=np.int8), (u, v)), shape=(len(lat), len(lat)))
    _, label = connected_components(graph, directed=False)
    keep = np.bincount(label)[label[u]] >= rules.min_component_nodes
    u, v = u[keep], v[keep]

    used, renumbered = np.unique(np.concatenate([u, v]), return_inverse=True)
    if len(used) < MIN_NODES:
        raise InvalidMap(f"the walking network has only {len(used)} points")
    u, v = renumbered[: len(u)], renumbered[len(u) :]
    lat, lon, u, v = _split_long(lat[used], lon[used], u, v, rules.max_segment_m)
    length = haversine_m(lat[u], lon[u], lat[v], lon[v])
    np.savez(
        out / "walk.npz",
        lat=lat,
        lon=lon,
        u=u.astype(np.int32),
        v=v.astype(np.int32),
        length=length.astype(np.float32),
        max_segment_m=rules.max_segment_m,
    )
    (out / "boundary.wkb").write_bytes(shapely.to_wkb(boundary))
    return {
        "nodes": len(lat),
        "segments": len(u),
        "walkway_miles": round(float(length.sum()) / MILE_M),
        "map_date": _map_date(source),
    }


def _map_date(source: Path) -> str | None:
    header = osmium.io.Reader(str(source), osm.NOTHING).header()
    return header.get("osmosis_replication_timestamp") or header.get("timestamp") or None
