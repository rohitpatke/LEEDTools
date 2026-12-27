import pytest
from osm_grid import SIZE, at, node, write_grid

from transit_points.config import load_places
from transit_points.walk import WalkNetwork
from transit_points.walk_build import InvalidMap, build_network, is_walkable

OSM = load_places().osm


def network(folder, **options):
    folder.mkdir(exist_ok=True)
    build_network(write_grid(folder / "grid.osm", **options), OSM, folder)
    return WalkNetwork(folder)


@pytest.fixture(scope="module")
def grid(tmp_path_factory):
    return network(tmp_path_factory.mktemp("grid"))


def distance(net, a, b, limit=2000, snap=150):
    return net.measure(a, [b], limit, snap)[1][0]


def test_walks_follow_the_streets_not_a_straight_line(grid):
    walk = distance(grid, at(10, 10), at(13, 14))
    assert walk.distance_m == pytest.approx(700, abs=0.5)  # a straight line would be 500


def test_points_partway_along_a_block(grid):
    assert distance(grid, at(10.3, 10), at(12, 10.6)).distance_m == pytest.approx(230, abs=0.5)


def test_two_points_on_the_same_block(grid):
    assert distance(grid, at(10.2, 10), at(10.9, 10)).distance_m == pytest.approx(70, abs=0.5)


def test_site_and_stop_at_the_same_spot(grid):
    assert distance(grid, at(10, 10), at(10, 10)).distance_m == pytest.approx(0, abs=0.01)


def test_the_hop_to_the_street_is_included(grid):
    # 30 m off the street at the start and 20 m at the end.
    walk = distance(grid, at(10.5, 10.3), at(12.5, 9.8))
    assert walk.distance_m == pytest.approx(200 + 30 + 20, abs=1)


def test_path_starts_at_the_site_and_ends_at_the_stop(grid):
    a, b = at(10.5, 10.2), at(12.5, 9.8)
    path = distance(grid, a, b).path
    assert (path[0], path[-1]) == (a, b)


def test_walk_goes_around_a_barrier(tmp_path):
    """A river between columns 10 and 11 with one bridge, at row 20."""
    river = {((10, y), (11, y)) for y in range(SIZE) if y != 20}
    walk = distance(network(tmp_path, removed=river), at(10, 18), at(11, 18))
    assert walk.distance_m == pytest.approx(500, abs=0.5)


def test_no_route_across_a_barrier(tmp_path):
    # Both banks are long enough to be kept as separate pieces.
    river = {((17, y), (18, y)) for y in range(SIZE)}
    assert distance(network(tmp_path, removed=river), at(17, 10), at(18, 10)) is None


def test_limit_is_respected(grid):
    assert distance(grid, at(10, 10), at(14, 10), limit=401)
    assert distance(grid, at(10, 10), at(14, 10), limit=399) is None


def test_points_far_from_any_path(grid):
    snap, walks = grid.measure(at(-3, 10), [at(1, 10)], 2000, 150)
    assert snap is None and walks == [None]
    assert distance(grid, at(1, 10), at(-3, 10)) is None


def test_small_scraps_of_path_are_ignored(tmp_path):
    """A stub inside a courtyard is closer to the site but leads nowhere."""
    lat1, lon1 = at(10.5, 10.45)
    lat2, lon2 = at(10.5, 10.55)
    net = network(
        tmp_path,
        extra_nodes=f'<node id="8001" lat="{lat1}" lon="{lon1}"/>'
        f'<node id="8002" lat="{lat2}" lon="{lon2}"/>',
        extra_ways='<way id="80001"><nd ref="8001"/><nd ref="8002"/>'
        '<tag k="highway" v="footway"/></way>',
    )
    assert distance(net, at(10.5, 10.45), at(12, 10)).distance_m == pytest.approx(195, abs=1)


def test_motorway_is_no_shortcut(tmp_path):
    way = (
        f'<way id="80001"><nd ref="{node(10, 10)}"/><nd ref="{node(13, 14)}"/>'
        '<tag k="highway" v="{kind}"/></way>'
    )
    for kind, meters in (("motorway", 700), ("footway", 500)):
        net = network(tmp_path / kind, extra_ways=way.replace("{kind}", kind))
        assert distance(net, at(10, 10), at(13, 14)).distance_m == pytest.approx(meters, abs=1)


def test_city_limits(grid):
    assert grid.contains(*at(5, 5))
    assert not grid.contains(*at(SIZE + 6, 5))


def test_damaged_and_empty_maps_are_rejected(tmp_path):
    bad = tmp_path / "bad.osm"
    bad.write_text("<osm><node")
    with pytest.raises(InvalidMap):
        build_network(bad, OSM, tmp_path)
    all_blocks = {
        ((x, y), to) for x in range(SIZE) for y in range(SIZE) for to in ((x + 1, y), (x, y + 1))
    }
    with pytest.raises(InvalidMap, match="no walkable"):
        build_network(write_grid(tmp_path / "e.osm", removed=all_blocks), OSM, tmp_path)


@pytest.mark.parametrize(("tags", "expected"), [
    ({"highway": "footway"}, True),
    ({"highway": "steps"}, True),
    ({"highway": "residential"}, True),
    ({"building": "yes"}, False),
    ({"highway": "motorway"}, False),
    ({"highway": "motorway", "foot": "yes"}, False),
    ({"highway": "cycleway"}, False),
    ({"highway": "trunk"}, False),
    ({"highway": "trunk", "sidewalk": "both"}, True),
    ({"highway": "trunk", "foot": "designated"}, True),
    ({"highway": "residential", "sidewalk": "separate"}, False),
    ({"highway": "service", "access": "private"}, False),
    ({"highway": "service", "access": "private", "foot": "yes"}, True),
    ({"highway": "footway", "foot": "no"}, False),
    ({"highway": "service", "service": "private"}, False),
    ({"highway": "pedestrian", "area": "yes"}, False),
])  # fmt: skip
def test_what_counts_as_walkable(tags, expected):
    assert is_walkable(tags, OSM) is expected
