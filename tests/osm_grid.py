"""A made-up street grid, as an OpenStreetMap file, in the middle of Manhattan."""

from __future__ import annotations

import math
from pathlib import Path

SIZE = 36
STEP_M = 100.0
LAT0, LON0 = 40.74, -73.99
DLAT = math.degrees(STEP_M / 6_371_008.8)
DLON = DLAT / math.cos(math.radians(LAT0))


def at(x: float, y: float) -> tuple[float, float]:
    """The point x blocks east and y blocks north of the corner."""
    return LAT0 + y * DLAT, LON0 + x * DLON


def node(x: int, y: int) -> int:
    return 1 + y * SIZE + x


def write_grid(
    path: Path,
    removed: set[tuple] = frozenset(),
    extra_ways: str = "",
    extra_nodes: str = "",
    boundary=(-5, -5, SIZE + 5, SIZE + 5),
) -> Path:
    """removed: blocks to leave out, as ((x, y), (x, y)) pairs."""
    lines = ['<?xml version="1.0"?><osm version="0.6">']
    for y in range(SIZE):
        for x in range(SIZE):
            lat, lon = at(x, y)
            lines.append(f'<node id="{node(x, y)}" lat="{lat:.7f}" lon="{lon:.7f}"/>')
    x1, y1, x2, y2 = boundary
    for i, corner in enumerate([(x1, y1), (x2, y1), (x2, y2), (x1, y2)]):
        lat, lon = at(*corner)
        lines.append(f'<node id="{9001 + i}" lat="{lat:.7f}" lon="{lon:.7f}"/>')
    lines.append(extra_nodes)
    way = 1
    for y in range(SIZE):
        for x in range(SIZE):
            for to in ((x + 1, y), (x, y + 1)):
                if max(to) < SIZE and ((x, y), to) not in removed:
                    lines.append(
                        f'<way id="{way}"><nd ref="{node(x, y)}"/><nd ref="{node(*to)}"/>'
                        '<tag k="highway" v="residential"/></way>'
                    )
                    way += 1
    lines.append(extra_ways)
    refs = "".join(f'<nd ref="{9001 + i % 4}"/>' for i in range(5))
    lines.append(f'<way id="90001">{refs}</way>')
    lines.append(
        '<relation id="175905"><member type="way" ref="90001" role="outer"/>'
        '<tag k="type" v="boundary"/><tag k="boundary" v="administrative"/></relation>'
    )
    lines.append("</osm>")
    path.write_text("\n".join(lines))
    return path
