"""A fixed schedule with answers worked out by hand. See golden/README.md before changing one."""

import zipfile
from pathlib import Path

import pytest
from fake_city import SECRET, build
from test_report import read, squash

from transit_points.report import Renderer

GOLDEN = Path(__file__).parent / "golden" / "gtfs"
# version -> weekend trips, points for the tier, extra point, total
EXPECTED = {"v4": (84, 1, 1, 2), "v4.1": (108, 2, 0, 2), "v5": (108, 2, 0, 2)}


@pytest.fixture(scope="module")
def calculator(tmp_path_factory):
    root = tmp_path_factory.mktemp("golden")
    with zipfile.ZipFile(root / "golden.zip", "w") as z:
        for path in sorted(GOLDEN.iterdir()):
            z.write(path, path.name)
    return build(root, root / "golden.zip")


@pytest.mark.parametrize("version", EXPECTED)
def test_result_and_pdf_match_the_hand_worked_answers(calculator, version):
    result = list(calculator.run(version, SECRET))[-1]["result"]
    score = result["score"]
    weekend, base, bonus, points = EXPECTED[version]
    assert (score["weekday_trips"], score["weekend_trips"]) == (132, weekend)
    assert (score["base_points"], score["bonus_points"], score["points"]) == (base, bonus, points)
    assert list(result["trips_by_day"].values()) == [132] * 5 + [108, 60]

    routes = {r["route"]: r for r in result["routes"]}
    assert set(routes) == {"A", "R"}
    assert routes["A"]["walk_mi"] == pytest.approx(0.124, abs=0.0006)
    assert routes["R"]["walk_mi"] == pytest.approx(0.373, abs=0.0006)
    assert list(routes["A"]["by_day"].values()) == [72] * 5 + [48, 24]
    assert list(routes["R"]["by_day"].values()) == [60] * 5 + [60, 36]
    assert {e["route"] for e in result["excluded"]} == {"C"}
    assert [result["choices"][k]["points"] for k in ("lowest", "best")] == [points, points]

    pages = read(Renderer().render(result, None))
    summary = squash(pages[1])
    assert f"{points}of{score['max_points']}points" in summary
    assert "Weekdaytrips132" in summary
    assert f"Weekendtrips{weekend}" in summary


def test_v4_shares_match_the_hand_worked_answers(calculator):
    result = list(calculator.run("v4", SECRET))[-1]["result"]
    shares = {r["route"]: r["share"] for r in result["routes"]}
    assert shares["A"] == pytest.approx({"weekday": 0.545, "weekend": 0.429}, abs=0.0006)
    assert shares["R"] == pytest.approx({"weekday": 0.455, "weekend": 0.571}, abs=0.0006)
