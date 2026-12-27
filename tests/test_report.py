"""The PDF: it must repeat the stored result exactly, and must never load anything."""

import copy
import io
import re

import mapbox_vector_tile
import numpy as np
import pytest
import shapely
from fake_city import SECRET, build
from fastapi.testclient import TestClient
from pypdf import PdfReader
from weasyprint.urls import FatalURLFetchingError, URLFetcher

from transit_points import report, report_map
from transit_points.api import create_app
from transit_points.config import load_modes, load_rules
from transit_points.report import Renderer, ReportError, build_html, grid, write_pdf
from transit_points.turns import Busy


@pytest.fixture(scope="module")
def calculator(tmp_path_factory):
    return build(tmp_path_factory.mktemp("data"))


@pytest.fixture(scope="module")
def results(calculator):
    return {
        key: list(calculator.run(version, address))[-1]["result"]
        for key, version, address in (
            ("v5", "v5", SECRET),
            ("v4", "v4", SECRET),
            ("none", "v4.1", "99 REMOTE STREET"),
        )
    }


@pytest.fixture(scope="module")
def pages(results):
    return {key: read(Renderer().render(result, None)) for key, result in results.items()}


def read(pdf: bytes) -> list[str]:
    return [" ".join(p.extract_text().split()) for p in PdfReader(io.BytesIO(pdf)).pages]


def squash(text: str) -> str:
    return "".join(text.split())


@pytest.mark.parametrize("key", ["v5", "v4", "none"])
def test_every_page_says_what_it_is(results, pages, key):
    result = results[key]
    for i, page in enumerate(pages[key], start=1):
        assert result["address"] in page
        assert result["version_label"] in page
        assert "Estimate only" in page
        assert f"Generated {report.day(result['generated_at'])}" in page
        assert f"Week of {report.day(result['data'][0]['week_of'])}" in page
        assert f"Page {i} of {len(pages[key])}" in page


@pytest.mark.parametrize("key", ["v5", "v4", "none"])
def test_totals_match_the_stored_result(results, pages, key):
    # Text extraction drops some spaces between blocks, so none are compared.
    result, text = results[key], [squash(page) for page in pages[key]]
    score = result["score"]
    assert squash("Transit points estimate") in text[0] and "500feet" in text[0]
    assert squash(f"{score['points']} of {score['max_points']} points") in text[1]
    assert squash(f"Weekday trips {score['weekday_trips']:,} {score['weekday']}") in text[1]
    assert squash(f"Weekend trips {score['weekend_trips']:,}") in text[1]
    assert squash(score["weekend_note"]) in text[1]
    assert squash(result["completeness"]["summary"]) in text[1]
    next_tier = score["next_tier"]
    assert squash(f"Margin to next tier {next_tier['points']} point") in text[1]
    if next_tier["weekend_needed"]:
        assert squash(f"{next_tier['weekend_needed']} more weekend trip") in text[1]
    if result["routes"]:
        assert (
            squash(f"Total trips {score['weekday_trips']:,} {score['weekend_trips']:,}") in text[2]
        )
    for r in result["routes"]:
        row = f"{r['walk_mi']:.3f} mi {r['weekday_trips']:,} {r['weekend_trips']:,}"
        assert squash(row) in text[2]
    for note in [
        *result["assumptions"],
        *result["warnings"],
        *result["not_evaluated"],
        *(c["text"] for c in result["checklist"]),
        result["scope"],
    ]:
        assert squash(note) in "".join(text)


def test_appendix_lists_every_departure(results, pages):
    text = " ".join(pages["v5"])
    for r in results["v5"]["routes"]:
        rows = grid(*(s["departures"] for s in r["schedules"]))
        assert sum(len(a.split()) for _, a, _ in rows) == r["weekday_trips"]
        assert sum(len(b.split()) for _, _, b in rows) == r["weekend_trips"]
        for hour, a, b in rows:
            assert " ".join(f"{hour} {a} {b}".split()) in text


def test_grid_uses_clock_hours():
    assert grid([0, 59, 60, 43_200, 86_399], [18_000]) == [
        ("12 AM", "00 00 01", ""),
        ("5 AM", "", "00"),
        ("12 PM", "00", ""),
        ("11 PM", "59", ""),
    ]


def test_excluded_stops_have_reasons(results, pages):
    assert results["v5"]["excluded"]
    assert "Farther than 0.25 mi" in pages["v5"][2]


def test_every_mode_has_an_icon():
    assert set(load_modes()) == set(load_rules().distance_limits_mi)
    assert all(m["label"] and m["icon"] for m in load_modes().values())


# Untrusted text and blocked fetching

EVIL = "<img src='file:///etc/passwd'><script>x</script><style>@import 'http://x.test/'</style>"


def test_text_from_feeds_is_escaped(results):
    result = copy.deepcopy(results["v5"])
    result["address"] = EVIL
    for row in (*result["routes"], *result["excluded"]):
        row |= {"route": EVIL, "stop": EVIL, "agency": row["agency"], "reason": EVIL}
    result["routes"][0]["direction"] = EVIL
    result["warnings"].append(EVIL)
    html = build_html(result, None)
    assert "&lt;img src=" in html
    assert "<img" not in html and "<script" not in html and html.count("<style") == 1
    assert read(write_pdf(html))[0].count("file:///etc/passwd") >= 1  # shown as plain text


@pytest.mark.parametrize("html", [
    '<img src="file:///etc/hostname">',
    '<img src="http://127.0.0.1:9/x.png">',
    '<img src="data:image/png;base64,AAAA">',
    '<link rel="stylesheet" href="file:///etc/hostname">',
    '<style>@import "http://127.0.0.1:9/x.css";</style>',
    '<p style="background: url(file:///etc/hostname)">x</p>',
    '<link rel="attachment" href="file:///etc/hostname">',
    '<svg width="9" height="9"><image href="file:///etc/hostname" width="9" height="9"/></svg>',
    '<object data="file:///etc/hostname">x</object>',
    '<style>@font-face { font-family: x; src: url(file:///etc/hostname) }</style><p>x</p>',
])  # fmt: skip
def test_nothing_can_be_fetched(html, monkeypatch):
    seen = []
    monkeypatch.setattr(URLFetcher, "fetch", lambda *a, **k: seen.append(a) or 1 / 0)
    try:
        pdf = write_pdf(html)
    except FatalURLFetchingError:
        pdf = b""
    assert seen == []  # the real fetcher is never reached
    if pdf:
        assert not PdfReader(io.BytesIO(pdf)).attachments


def test_slow_reports_are_stopped(results):
    with pytest.raises(ReportError, match="timed out"):
        Renderer(timeout_s=0.05).render(results["v5"], None)


def test_only_so_many_at_once(results):
    renderer = Renderer(at_once=1, wait_s=0.01)
    with renderer.turns.turn(), pytest.raises(Busy):
        renderer.render(results["v5"], None)


def test_server_secrets_do_not_reach_the_renderer(results, monkeypatch):
    seen = {}

    def run(*args, **options):
        seen.update(options["env"])
        raise report.subprocess.TimeoutExpired("x", 1)

    monkeypatch.setenv("SOME_TOKEN", "secret")
    monkeypatch.setattr(report.subprocess, "run", run)
    with pytest.raises(ReportError):
        Renderer().render(results["v5"], None)
    assert seen and "SOME_TOKEN" not in seen


# The endpoint


@pytest.fixture
def client(calculator):
    return TestClient(create_app(calculator, {"report": 1000}))


def test_download(client, calculator, results):
    response = client.post("/api/report", json={"result_id": results["v5"]["result_id"]})
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"] == (
        'attachment; filename="leed-v5-transit-estimate.pdf"'
    )
    assert "1 of 4 points" in read(response.content)[1]


@pytest.mark.parametrize(("body", "status", "code"), [
    ({"result_id": "A" * 43}, 404, "result_expired"),
    ({"result_id": "../../etc/passwd"}, 422, "invalid_request"),
    ({}, 422, "invalid_request"),
    ({"result_id": "A" * 43, "score": 5}, 422, "invalid_request"),
    ({"result_id": "A" * 43, "html": "<b>5 points</b>"}, 422, "invalid_request"),
])  # fmt: skip
def test_only_a_stored_result_can_be_printed(client, body, status, code):
    response = client.post("/api/report", json=body)
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)


@pytest.mark.parametrize(("error", "status", "code"), [
    (Busy(), 503, "report_busy"), (ReportError("exit code 1"), 500, "report_failed"),
])  # fmt: skip
def test_failures_are_explained(calculator, results, error, status, code):
    class Broken:
        def render(self, *args):
            raise error

    broken = TestClient(create_app(calculator, renderer=Broken()))
    response = broken.post("/api/report", json={"result_id": results["v5"]["result_id"]})
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)


def test_reports_are_rate_limited(calculator):
    limited = TestClient(create_app(calculator, {"report": 1}))
    codes = [
        limited.post("/api/report", json={"result_id": "A" * 43}).status_code for _ in range(2)
    ]
    assert codes == [404, 429]


# The map


def view():
    return report_map.View.around(np.array([[-73.99, 40.74], [-73.98, 40.75]]))


def test_scale_matches_the_ground():
    v = view()
    a, b = v.lonlat(np.array([[-73.985, 40.74], [-73.985, 40.75]]))
    feet = np.hypot(*(b - a)) * v.feet_per_point
    assert feet == pytest.approx(3648, rel=0.002)  # 0.01 degrees of latitude
    assert b[1] < a[1]  # north is up


def test_tiles_are_drawn_and_names_escaped():
    v, count = view(), 2**report_map.ZOOM
    x, y = (float(n) * count for n in report_map.mercator(-73.985, 40.745))
    down = round(y % 1 * 4096)  # a street through the middle of the view
    x, y = int(x), int(y)
    square = shapely.box(0, 0, 4096, 4096)
    across = shapely.LineString([(0, down), (4096, down)])
    raw = mapbox_vector_tile.encode(
        [
            {"name": "ocean", "features": [{"geometry": square, "properties": {}}]},
            {"name": "water_polygons", "features": [{"geometry": square, "properties": {}}]},
            {"name": "street_labels",
             "features": [{"geometry": across, "properties": {"name": "<b>Main</b> Street"}}]},
        ],
        default_options={"y_coord_down": True},
    )  # fmt: skip
    found = report_map.Streets()
    report_map._read_tile(raw, x, y, count, v, found)
    # Two layers of water on top of each other are still water.
    (water,) = report_map._joined(found.shapes["water"])
    assert water.area > 10_000
    drawn = report_map._street_names(found.names, [])
    assert "&lt;b&gt;Main" in drawn and "<b>" not in drawn


def test_every_counted_place_has_a_number(results):
    svg = str(report_map.draw(results["v5"], load_modes(), None))
    places = {(r["lat"], r["lon"]) for r in results["v5"]["routes"]}
    assert len(re.findall(r'font-weight="700" fill="#fff">\d+<', svg)) == len(places)


def test_margin_reads_as_a_sentence(results):
    result = copy.deepcopy(results["v5"])
    result["score"]["next_tier"] |= {"weekday_needed": 203, "weekend_needed": 1}
    html = " ".join(build_html(result, None).split())
    assert "Needs 203 more weekday trips and 1 more weekend trip<" in html
    result["score"]["next_tier"] |= {"weekday_needed": 0}
    html = " ".join(build_html(result, None).split())
    assert "Needs 1 more weekend trip<" in html
