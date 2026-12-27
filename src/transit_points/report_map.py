"""Draws the report's map as SVG: north up, to scale, from the same tiles as the web page."""

from __future__ import annotations

import gzip
import math
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import mapbox_vector_tile
import numpy as np
import shapely
from markupsafe import Markup, escape
from pmtiles.reader import MmapSource, Reader

from .geo import EARTH_M

ZOOM = 14
MAX_TILES = 64
WIDTH, HEIGHT = 525.0, 505.0  # points
ACCENT, INK, MUTED = "#0b5c8a", "#1c1f22", "#5c5f63"
GREEN = {
    "park", "forest", "grass", "meadow", "garden", "golf_course", "cemetery",
    "recreation_ground", "village_green", "scrub", "grassland", "wood",
}  # fmt: skip
MAJOR = {"motorway", "trunk", "primary", "secondary", "tertiary"}
MINOR = {"unclassified", "residential", "living_street", "busway", "pedestrian", "service"}
RAIL = {"rail", "light_rail", "subway", "tram"}
SCALES_FT = (100, 200, 300, 500, 1000, 1500, 2000, 3000, 5000)


def mercator(lon, lat):
    """Positions on a square world map from 0 to 1, with y pointing down."""
    s = np.sin(np.radians(lat))
    return (np.asarray(lon) + 180) / 360, 0.5 - np.log((1 + s) / (1 - s)) / (4 * math.pi)


@dataclass
class View:
    """Turns coordinates into points on the page."""

    west: float
    north: float
    per_point: float  # world units per point on the page
    feet_per_point: float

    @classmethod
    def around(cls, lonlat: np.ndarray) -> View:
        x, y = mercator(lonlat[:, 0], lonlat[:, 1])
        # Metres on the ground per world unit, at this latitude.
        ground = 2 * math.pi * EARTH_M * math.cos(math.radians(float(lonlat[:, 1].mean())))
        smallest = 500 / ground
        across = max(float(np.ptp(x)), smallest) * 1.14
        down = max(float(np.ptp(y)), smallest) * 1.14
        per_point = max(across / WIDTH, down / HEIGHT)
        cx, cy = (x.min() + x.max()) / 2, (y.min() + y.max()) / 2
        return cls(
            float(cx - per_point * WIDTH / 2),
            float(cy - per_point * HEIGHT / 2),
            per_point,
            per_point * ground * 3.28084,
        )

    def world(self, xy: np.ndarray) -> np.ndarray:
        return (xy - [self.west, self.north]) / self.per_point

    def lonlat(self, xy: np.ndarray) -> np.ndarray:
        return self.world(np.column_stack(mercator(xy[:, 0], xy[:, 1])))


@dataclass
class Streets:
    """The background, already in page points and cut to the page."""

    shapes: dict[str, list] = field(default_factory=lambda: defaultdict(list))
    names: dict[str, list] = field(default_factory=lambda: defaultdict(list))


def read_streets(path: Path, view: View) -> Streets:
    found, count = Streets(), 2**ZOOM
    first = [math.floor(v * count) for v in (view.west, view.north)]
    last = [
        math.floor((view.west + view.per_point * WIDTH) * count),
        math.floor((view.north + view.per_point * HEIGHT) * count),
    ]
    tiles = [(x, y) for x in range(first[0], last[0] + 1) for y in range(first[1], last[1] + 1)]
    if len(tiles) > MAX_TILES:
        raise ValueError("the map covers too much ground")
    with path.open("rb") as f:
        reader = Reader(MmapSource(f))
        for x, y in tiles:
            data = reader.get(ZOOM, x, y)
            if data:
                raw = gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data
                _read_tile(raw, x, y, count, view, found)
    return found


def _read_tile(raw: bytes, x: int, y: int, count: int, view: View, found: Streets) -> None:
    layers = mapbox_vector_tile.decode(raw, default_options={"y_coord_down": True})

    def each(name: str, use: Callable[[dict, object], None]) -> None:
        layer = layers.get(name)
        if not layer:
            return
        size = layer["extent"]

        def to_page(xy):
            return view.world((np.asarray(xy) / size + [x, y]) / count)

        for feature in layer["features"]:
            shape = shapely.transform(shapely.geometry.shape(feature["geometry"]), to_page)
            shape = shapely.clip_by_rect(shape, -5, -5, WIDTH + 5, HEIGHT + 5)
            if not shape.is_empty:
                use(feature["properties"], shape)

    def street(p, shape):
        kind = p.get("kind")
        if kind in MAJOR:
            found.shapes["major"].append(shape)
        elif kind in MINOR:
            found.shapes["minor"].append(shape)
        elif kind in RAIL and not p.get("tunnel"):
            found.shapes["rail"].append(shape)

    def name(p, shape):
        if p.get("name"):
            found.names[str(p["name"])].append(shape)

    each("land", lambda p, s: found.shapes["park"].append(s) if p.get("kind") in GREEN else None)
    each("ocean", lambda p, s: found.shapes["water"].append(s))
    each("water_polygons", lambda p, s: found.shapes["water"].append(s))
    each("pier_polygons", lambda p, s: found.shapes["pier"].append(s))
    each("streets", street)
    each("street_labels", name)


def _ring(coords, close: bool) -> str:
    text = "L".join(f"{x:.1f} {y:.1f}" for x, y in coords)
    return f"M{text}{'Z' if close else ''}"


def path_data(shapes) -> str:
    out = []
    for part in shapely.get_parts(shapely.get_parts(np.array(list(shapes), dtype=object))):
        if part.geom_type == "Polygon":
            out += [_ring(ring.coords, True) for ring in (part.exterior, *part.interiors)]
        elif part.geom_type == "LineString":
            out.append(_ring(part.coords, False))
    return "".join(out)


def _path(shapes, **style) -> str:
    data = path_data(shapes)
    if not data:
        return ""
    attributes = "".join(f' {k.replace("_", "-")}="{escape(v)}"' for k, v in style.items())
    return f'<path d="{data}" fill-rule="evenodd"{attributes}/>'


def _joined(shapes: list) -> list:
    """Overlapping pieces, as at the edges of tiles, would otherwise cancel each other out."""
    return [shapely.union_all(shapely.make_valid(np.array(shapes, dtype=object)))]


def icon(paths: dict, mode: str, size: float, color: str, x: float = 0, y: float = 0) -> str:
    return (
        f'<g transform="translate({x:.1f} {y:.1f}) scale({size / 24:.4f})">'
        f'<path fill-rule="evenodd" fill="{color}" d="{paths[mode]["icon"]}"/></g>'
    )


def counted_mark(modes: dict, mode: str, x: float, y: float) -> str:
    return (
        f'<circle cx="{x:.1f}" cy="{y:.1f}" r="8" fill="{ACCENT}" stroke="#fff" '
        f'stroke-width="1.5"/>{icon(modes, mode, 10, "#fff", x - 5, y - 5)}'
    )


def excluded_mark(modes: dict, mode: str, x: float, y: float) -> str:
    return (
        f'<rect x="{x - 4.5:.1f}" y="{y - 4.5:.1f}" width="9" height="9" fill="#fff" '
        f'stroke="{MUTED}" stroke-width=".8"/>{icon(modes, mode, 7, MUTED, x - 3.5, y - 3.5)}'
    )


def pin(x: float, y: float, scale: float = 0.6, number: int | None = None) -> str:
    mark = '<circle cx="16" cy="15" r="5" fill="#fff"/>'
    if number:
        mark = (
            '<text x="16" y="21" text-anchor="middle" font-size="17" font-weight="700" '
            f'fill="#fff">{number}</text>'
        )
    return (
        f'<g transform="translate({x - 16 * scale:.1f} {y - 39 * scale:.1f}) scale({scale})">'
        f'<path d="M16 1A14 14 0 0 0 2 15c0 10 14 24 14 24s14-14 14-24A14 14 0 0 0 16 1z" '
        f'fill="{INK}" stroke="#fff" stroke-width="2"/>{mark}</g>'
    )


def _street_names(names: dict[str, list], taken: list) -> str:
    """One label on the longest straight-enough run of each street, where there is room."""
    runs = []
    for name, shapes in names.items():
        lines = [p for s in shapes for p in shapely.get_parts(s) if p.geom_type == "LineString"]
        if lines:
            merged = shapely.line_merge(shapely.union_all(lines))
            longest = max(shapely.get_parts(merged), key=lambda part: part.length)
            runs.append((longest.length, name, longest))
    out = []
    for length, name, line in sorted(runs, key=lambda r: (-r[0], r[1])):
        wide = len(name) * 3.6
        if length < wide * 1.1:
            continue
        for share in (0.5, 0.3, 0.7, 0.15, 0.85):
            middle = length * share
            if middle < wide / 2 or middle + wide / 2 > length:
                continue
            a = line.interpolate(middle - wide / 2)
            b = line.interpolate(middle + wide / 2)
            if a.distance(b) < wide * 0.96:  # too bent for straight text
                continue
            x, y = (a.x + b.x) / 2, (a.y + b.y) / 2
            space = shapely.LineString([a, b]).buffer(4)
            inside = 6 < x < WIDTH - 6 and 6 < y < HEIGHT - 6
            if not inside or any(space.intersects(t) for t in taken):
                continue
            taken.append(space)
            angle = math.degrees(math.atan2(b.y - a.y, b.x - a.x))
            angle = angle - 180 if angle > 90 else angle + 180 if angle <= -90 else angle
            place = f'transform="translate({x:.1f} {y:.1f}) rotate({angle:.1f})"'
            text = f'{place} y="2.2" text-anchor="middle" font-size="6.5"'
            out.append(
                f'<text {text} fill="#fff" stroke="#fff" stroke-width="2" '
                f'stroke-linejoin="round">{escape(name)}</text>'
                f'<text {text} fill="#4a4a45">{escape(name)}</text>'
            )
            break
    return "".join(out)


def _scale(view: View) -> str:
    feet = max(ft for ft in SCALES_FT if ft == SCALES_FT[0] or ft / view.feet_per_point <= 130)
    long = feet / view.feet_per_point
    x, y = 14, HEIGHT - 14
    return (
        f'<rect x="{x - 6}" y="{y - 17}" width="{long + 12:.1f}" height="24" fill="#fff" '
        f'fill-opacity=".9"/><path d="M{x} {y - 4}v4h{long:.1f}v-4" fill="none" '
        f'stroke="{INK}" stroke-width="1.5"/><text x="{x + long / 2:.1f}" y="{y - 6}" '
        f'text-anchor="middle" font-size="8" fill="{INK}">{feet:,} feet</text>'
    )


def _north() -> str:
    x = WIDTH - 22
    return (
        f'<g transform="translate({x} 12)"><rect x="-11" y="-6" width="22" height="40" '
        f'fill="#fff" fill-opacity=".9"/><path d="M0 0l7 18-7-4.5-7 4.5z" fill="{INK}"/>'
        f'<text y="30" text-anchor="middle" font-size="11" font-weight="700" fill="{INK}">N</text>'
        "</g>"
    )


def map_keys(result: dict) -> dict[tuple[float, float], int]:
    """A number for each place with a counted stop, closest first."""
    places = {}
    for r in sorted(result["routes"], key=lambda r: (r["walk_mi"], r["stop"])):
        places.setdefault((r["lat"], r["lon"]), len(places) + 1)
    return places


def _numbers(keys: dict, marks: dict) -> list[str]:
    """A small tag at whichever corner of each mark is the least crowded."""
    out, placed = [], []
    circles = {place: shapely.Point(p).buffer(8) for place, p in marks.items()}
    for place, number in keys.items():
        x, y = marks[place]
        wide, high = 5 + 3.6 * len(str(number)), 8.5
        others = [c for other, c in circles.items() if other != place]
        best = None
        for left, top in (
            (x + 4, y - 13), (x - 4 - wide, y - 13), (x + 4, y + 4.5), (x - 4 - wide, y + 4.5),
        ):  # fmt: skip
            box = shapely.box(left, top, left + wide, top + high)
            crowd = sum(box.intersection(o).area for o in others)
            crowd += 10 * sum(box.intersection(o).area for o in placed)
            if best is None or crowd < best[0]:
                best = crowd, left, top, box
        _, left, top, box = best
        placed.append(box)
        out.append(
            f'<rect x="{left:.1f}" y="{top:.1f}" width="{wide}" height="{high}" rx="2" '
            f'fill="{INK}" stroke="#fff" stroke-width=".7"/>'
            f'<text x="{left + wide / 2:.1f}" y="{top + 6.6:.1f}" text-anchor="middle" '
            f'font-size="6.5" font-weight="700" fill="#fff">{number}</text>'
        )
    return out


def draw(result: dict, modes: dict, tiles: Path | None) -> Markup:
    keys = map_keys(result)
    site = result["site"]
    counted = {}
    for r in result["routes"]:
        counted.setdefault((r["lat"], r["lon"]), r["mode"])
    others = {}
    for e in result["excluded"]:
        if (e["lat"], e["lon"]) not in counted:
            others.setdefault((e["lat"], e["lon"]), e["mode"])

    areas = {a["miles"]: shapely.geometry.shape(a["shape"]) for a in result["areas"]}
    near = min(areas)
    show = np.vstack(
        [
            [[e["lon"], e["lat"]] for e in site["entrances"]],
            shapely.get_coordinates(areas[near]),
            np.array([(lon, lat) for lat, lon in counted]).reshape(-1, 2),
        ]
    )
    view = View.around(show)
    streets = read_streets(tiles, view) if tiles else Streets()

    def at(place):
        return view.lonlat(np.array([[place[1], place[0]]]))[0]

    starts = [at((e["lat"], e["lon"])) for e in site["entrances"]]
    marks = {place: at(place) for place in counted}
    # Street names keep clear of these.
    taken = [shapely.Point(p).buffer(9) for p in marks.values()]
    taken += [shapely.Point(at(place)).buffer(6) for place in others]
    taken += [shapely.box(x - 10, y - 24, x + 10, y + 2) for x, y in starts]
    taken += [
        shapely.box(0, HEIGHT - 32, 150, HEIGHT),
        shapely.box(WIDTH - 36, 0, WIDTH, 48),
        shapely.box(WIDTH - 130, HEIGHT - 12, WIDTH, HEIGHT),
    ]

    s = streets.shapes
    line = {"fill": "none", "stroke_linejoin": "round", "stroke_linecap": "round"}
    layers = [
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#f4f3ef"/>',
        _path(_joined(s["park"]), fill="#dfe9d5"),
        _path(_joined(s["water"]), fill="#c3d9e6"),
        _path(_joined(s["pier"]), fill="#f4f3ef"),
        _path(s["minor"], stroke="#cbc6bb", stroke_width=2.6, **line),
        _path(s["major"], stroke="#cbc6bb", stroke_width=4.6, **line),
        _path(s["minor"], stroke="#fff", stroke_width=1.8, **line),
        _path(s["major"], stroke="#fff", stroke_width=3.8, **line),
        _path(s["rail"], stroke="#a9a59c", stroke_width=0.8, stroke_dasharray="4 2", fill="none"),
    ]
    for miles, shape in areas.items():
        style = {} if miles == near else {"stroke_dasharray": "5 3"}
        layers.append(
            _path(
                [shapely.transform(shape, view.lonlat)],
                fill=ACCENT,
                fill_opacity=0.09,
                stroke=ACCENT,
                stroke_width=1.2,
                **style,
            )  # fmt: skip
        )
    walks = [
        shapely.LineString(view.lonlat(np.array([(lon, lat) for lat, lon in r["path"]])))
        for r in result["routes"]
        if len(r["path"]) > 1
    ]
    layers += [
        _path(walks, stroke="#fff", stroke_width=3.6, **line),
        _path(walks, stroke=INK, stroke_width=1.6, **line),
        _street_names(streets.names, taken),
    ]
    layers += [excluded_mark(modes, mode, *at(place)) for place, mode in others.items()]
    # The closest stops are drawn on top, then the pin, then the numbers.
    for place, _ in sorted(keys.items(), key=lambda item: -item[1]):
        x, y = marks[place]
        layers.append(counted_mark(modes, counted[place], x, y))
    for i, (x, y) in enumerate(starts, 1):
        layers.append(pin(x, y, number=i if len(starts) > 1 else None))
    layers += _numbers(keys, marks)
    layers += [
        _scale(view),
        _north(),
        f'<rect x="{WIDTH - 124}" y="{HEIGHT - 11}" width="124" height="11" fill="#fff" '
        f'fill-opacity=".9"/><text x="{WIDTH - 4}" y="{HEIGHT - 3}" text-anchor="end" '
        f'font-size="7" fill="{INK}">© OpenStreetMap contributors</text>',
        f'<rect x=".5" y=".5" width="{WIDTH - 1}" height="{HEIGHT - 1}" fill="none" '
        f'stroke="#767c82"/>',
    ]
    # Everything above is built from numbers, fixed text and escaped names.
    return Markup(  # noqa: S704
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}pt" height="{HEIGHT}pt" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}">{"".join(layers)}</svg>'
    )
