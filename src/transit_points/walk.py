"""Measures walking distances from one site to many places along the walking network."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import shapely
from scipy.sparse import coo_array, csr_array
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

from .geo import haversine_m, to_lonlat, to_xy

Point = tuple[float, float]  # latitude, longitude
STREET_M = 18.0  # how far a walking area reaches to each side of a street
BLOCK_M2 = 60_000.0  # gaps up to this size count as city blocks and are filled in


@dataclass(frozen=True)
class Snap:
    """The closest spot on the network to a point: a fraction of the way along a segment."""

    segment: int
    fraction: float
    lat: float
    lon: float
    offset_m: float


@dataclass(frozen=True)
class Walk:
    distance_m: float
    path: list[Point]
    end_hop_m: float = 0.0  # straight line from the last path to the stop


class WalkNetwork:
    def __init__(self, folder: Path):
        with np.load(folder / "walk.npz", allow_pickle=False) as data:
            self.lat, self.lon = data["lat"], data["lon"]
            self.u, self.v = data["u"], data["v"]
            self.length = data["length"].astype(float)
            self.max_segment_m = float(data["max_segment_m"])
        self.boundary = shapely.from_wkb((folder / "boundary.wkb").read_bytes())
        shapely.prepare(self.boundary)
        self.xy = to_xy(self.lat, self.lon)
        self.tree = cKDTree(self.xy)
        # Which segments touch each node.
        count = len(self.u)
        ends = np.concatenate([self.u, self.v])
        segments = np.tile(np.arange(count), 2)
        self.touching = coo_array(
            (np.ones(2 * count, np.int8), (ends, segments)), shape=(len(self.lat), count)
        ).tocsr()

    def contains(self, lat: float, lon: float) -> bool:
        """True inside the New York City limits."""
        return bool(shapely.contains_xy(self.boundary, lon, lat))

    def _segments_at(self, nodes: np.ndarray) -> np.ndarray:
        if not len(nodes):
            return np.empty(0, np.int64)
        return np.unique(self.touching[np.sort(nodes)].indices)

    def snap(self, point: Point, limit_m: float) -> Snap | None:
        here = to_xy(*point)[0]
        nearest, _ = self.tree.query(here)
        if nearest > limit_m + self.max_segment_m:
            return None
        # No segment is longer than max_segment_m, so the closest one has an end this near.
        nodes = np.array(self.tree.query_ball_point(here, nearest + self.max_segment_m))
        segments = self._segments_at(nodes)
        start, end = self.xy[self.u[segments]], self.xy[self.v[segments]]
        along = end - start
        size = np.maximum((along**2).sum(axis=1), 1e-12)
        f = np.clip(((here - start) * along).sum(axis=1) / size, 0, 1)
        gap = np.hypot(*(start + f[:, None] * along - here).T)
        best = int(np.argmin(gap))
        segment, fraction = int(segments[best]), float(f[best])
        u, v = self.u[segment], self.v[segment]
        lat = float(self.lat[u] + fraction * (self.lat[v] - self.lat[u]))
        lon = float(self.lon[u] + fraction * (self.lon[v] - self.lon[u]))
        offset = float(haversine_m(*point, lat, lon))
        return Snap(segment, fraction, lat, lon, offset) if offset <= limit_m else None

    def _around(self, site: Point, limit_m: float):
        """The part of the network a walk of limit_m can use: it never leaves that circle.

        Returns the nodes, the segments, and each segment's ends as positions in nodes.
        """
        nodes = np.array(
            self.tree.query_ball_point(to_xy(*site)[0], limit_m * 1.01 + self.max_segment_m),
            dtype=np.int64,
        )
        nodes.sort()
        segments = self._segments_at(nodes)
        u, v = np.searchsorted(nodes, self.u[segments]), np.searchsorted(nodes, self.v[segments])
        size = len(nodes)
        inside = (u < size) & (v < size)
        inside[inside] = (nodes[u[inside]] == self.u[segments[inside]]) & (
            nodes[v[inside]] == self.v[segments[inside]]
        )
        return nodes, segments[inside], u[inside], v[inside]

    def areas(self, site: Point, limits_m: Sequence[float], max_snap_m: float) -> list:
        """For the map: the ground within each walking distance, as shapely shapes in degrees.

        Every street that can be reached is widened a little, and gaps the size of a city block
        are filled in. Counting never uses these shapes.
        """
        origin = self.snap(site, max_snap_m)
        if origin is None:
            return [shapely.MultiPolygon()] * len(limits_m)
        nodes, segments, u, v = self._around(site, max(limits_m))
        size = len(nodes)
        whole, f = self.length[origin.segment], origin.fraction
        ends = np.searchsorted(nodes, [self.u[origin.segment], self.v[origin.segment]])
        graph = _shortest_links(
            np.concatenate([u, [size, size]]),
            np.concatenate([v, ends]),
            np.concatenate(
                [
                    np.maximum(self.length[segments], 1e-6),
                    np.maximum([f * whole, (1 - f) * whole], 1e-6),
                ]
            ),
            size + 1,
        )
        away = origin.offset_m + dijkstra(graph, directed=False, indices=size, limit=max(limits_m))
        xy, length = self.xy[nodes], np.maximum(self.length[segments], 1e-6)
        here = to_xy(origin.lat, origin.lon)
        shapes = []
        for limit in limits_m:
            lines = [np.stack([to_xy(*site), here], axis=1)]
            for near, far in ((u, v), (v, u)):
                # How much of the segment can be walked, starting from this end.
                part = np.clip((limit - away[near]) / length, 0, 1)
                reached = part > 0
                a, b = xy[near[reached]], xy[far[reached]]
                lines.append(np.stack([a, a + part[reached, None] * (b - a)], axis=1))
            streets = shapely.linestrings(np.concatenate(lines))
            shape = shapely.union_all(shapely.buffer(streets, STREET_M, quad_segs=2))
            shape = shapely.simplify(_fill_blocks(shape), 2)
            shapes.append(shapely.transform(shape, to_lonlat))
        return shapes

    def measure(
        self, site: Point, targets: Sequence[Point], limit_m: float, max_snap_m: float
    ) -> tuple[Snap | None, list[Walk | None]]:
        """Shortest walk from site to each target, or None where there is none within limit_m.

        A walk includes the straight hop from the site to the closest path and from the path to
        the target.
        """
        origin = self.snap(site, max_snap_m)
        if origin is None:
            return None, [None] * len(targets)
        ends = [self.snap(target, max_snap_m) for target in targets]

        nodes, segments, u, v = self._around(site, limit_m)
        size = len(nodes)

        # Snapped spots become extra nodes that cut their segment into pieces.
        spots = [origin, *ends]
        spot_lat = [s.lat if s else 0.0 for s in spots]
        spot_lon = [s.lon if s else 0.0 for s in spots]
        on_segment: dict[int, list[tuple[float, int]]] = defaultdict(list)
        for i, spot in enumerate(spots):
            if spot:
                on_segment[spot.segment].append((spot.fraction, size + i))
        extra_from, extra_to, extra_length = [], [], []
        for segment, cuts in on_segment.items():
            row = np.searchsorted(segments, segment)
            if row == len(segments) or segments[row] != segment:
                continue
            chain = [(0.0, int(u[row])), *sorted(cuts), (1.0, int(v[row]))]
            for (f1, n1), (f2, n2) in zip(chain, chain[1:], strict=False):
                extra_from.append(n1)
                extra_to.append(n2)
                # Zero would mean "no link" in a sparse matrix.
                extra_length.append(max((f2 - f1) * self.length[segment], 1e-6))
        rows = np.concatenate([u, np.array(extra_from, np.int64)])
        cols = np.concatenate([v, np.array(extra_to, np.int64)])
        lengths = np.concatenate([np.maximum(self.length[segments], 1e-6), extra_length])
        total = size + len(spots)
        graph = _shortest_links(rows, cols, lengths, total)
        distance, before = dijkstra(
            graph, directed=False, indices=size, limit=limit_m, return_predecessors=True
        )

        lat = np.concatenate([self.lat[nodes], spot_lat])
        lon = np.concatenate([self.lon[nodes], spot_lon])
        walks: list[Walk | None] = []
        for i, (target, end) in enumerate(zip(targets, ends, strict=True), start=1):
            if end is None or not np.isfinite(distance[size + i]):
                walks.append(None)
                continue
            meters = origin.offset_m + float(distance[size + i]) + end.offset_m
            if meters > limit_m:
                walks.append(None)
                continue
            path, node = [target], size + i
            while node >= 0:
                path.append((float(lat[node]), float(lon[node])))
                node = int(before[node])
            path.append(site)
            walks.append(Walk(meters, path[::-1], end.offset_m))
        return origin, walks


def _fill_blocks(shape):
    parts = [
        shapely.Polygon(
            part.exterior, [h for h in part.interiors if shapely.Polygon(h).area > BLOCK_M2]
        )
        for part in shapely.get_parts(shape)
    ]
    return shapely.union_all(parts)


def _shortest_links(rows, cols, lengths, total: int) -> csr_array:
    """Adjacency matrix keeping the shortest of any repeated links."""
    low, high = np.minimum(rows, cols), np.maximum(rows, cols)
    order = np.lexsort((lengths, high, low))
    low, high, lengths = low[order], high[order], lengths[order]
    first = np.ones(len(low), bool)
    first[1:] = (low[1:] != low[:-1]) | (high[1:] != high[:-1])
    first &= low != high
    return coo_array((lengths[first], (low[first], high[first])), shape=(total, total)).tocsr()
