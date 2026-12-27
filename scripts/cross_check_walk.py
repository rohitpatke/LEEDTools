"""Compares our walking distances with OSMnx and NetworkX around a few places.

Usage: python scripts/cross_check_walk.py MAP.osm.pbf
OSMnx needs about 11 GB of memory for the whole city, so this cuts out small areas.
"""

import random
import sys
import tempfile
from pathlib import Path

import networkx as nx
import osmium
import osmnx as ox

from transit_points.config import load_places
from transit_points.slot import Slot
from transit_points.walk import WalkNetwork
from transit_points.walk_build import is_walkable

PLACES = {
    "Midtown": (40.75273, -73.97722),
    "Bellerose": (40.7375, -73.7210),
    "New Dorp": (40.5734, -74.1172),
    "Red Hook": (40.6805, -74.0125),
}
REACH = 0.02  # degrees, about 1.4 miles


def main(source):
    rules = load_places().osm
    network = WalkNetwork(Slot(Path("data/places/walk")).folder())
    boxes = {
        name: osmium.osm.Box(lon - REACH, lat - REACH, lon + REACH, lat + REACH)
        for name, (lat, lon) in PLACES.items()
    }
    failures = 0
    with tempfile.TemporaryDirectory() as folder:
        writers = {
            name: osmium.BackReferenceWriter(f"{folder}/{name}.osm", ref_src=source)
            for name in PLACES
        }
        ways = (
            osmium.FileProcessor(source, osmium.osm.NODE | osmium.osm.WAY)
            .with_locations()
            .with_filter(osmium.filter.EntityFilter(osmium.osm.WAY))
            .with_filter(osmium.filter.KeyFilter("highway"))
        )
        for way in ways:
            if is_walkable(way.tags, rules):
                for name, box in boxes.items():
                    if any(n.location.valid() and box.contains(n.location) for n in way.nodes):
                        writers[name].add(way)
        for name, center in PLACES.items():
            writers[name].close()
            graph = ox.graph_from_xml(f"{folder}/{name}.osm", bidirectional=True, simplify=False)
            start = ox.nearest_nodes(graph, center[1], center[0])
            theirs = nx.single_source_dijkstra_path_length(graph, start, 1200, weight="length")
            chosen = random.Random(1).sample(sorted(theirs), 300)  # noqa: S311
            spots = [(graph.nodes[n]["y"], graph.nodes[n]["x"]) for n in chosen]
            _, walks = network.measure(
                (graph.nodes[start]["y"], graph.nodes[start]["x"]), spots, 1300, 5
            )
            gaps = [
                abs(w.distance_m - theirs[n]) if w else 9999
                for n, w in zip(chosen, walks, strict=True)
            ]
            bad = sum(g > 1 for g in gaps)
            failures += bad
            print(f"{name}: 300 walks, largest difference {max(gaps):.2f} m, {bad} over 1 m")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
