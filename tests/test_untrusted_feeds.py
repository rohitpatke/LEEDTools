"""Feeds are untrusted input, and a bad one must never replace a good one."""

import hashlib
import io
import shutil
import zipfile

import httpx
import pytest
from gtfs import FEED, MONDAY, Builder

from transit_points.config import load_feeds
from transit_points.download import Download, DownloadError, download
from transit_points.ingest import InvalidFeed
from transit_points.safe_zip import UnsafeZip, extract
from transit_points.store import Store

ALLOWED = {"ok.test": ["https"]}
LIMITS = load_feeds().limits


def make_zip(path, *members):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members:
            z.writestr(name, data)
    return path


@pytest.mark.parametrize(
    "name", ["../stops.txt", "/etc/stops.txt", "a/../../stops.txt", "..\\stops.txt"]
)
def test_path_traversal_is_refused(tmp_path, name):
    source = make_zip(tmp_path / "z.zip", (name, "x"))
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(UnsafeZip, match="unsafe path"):
        extract(source, out, 100, 100)
    assert list(out.iterdir()) == []


def test_unknown_files_are_not_unpacked(tmp_path):
    source = make_zip(
        tmp_path / "z.zip", ("stops.txt", "x"), ("evil.sh", "x"), ("d/trips.txt", "x")
    )
    out = tmp_path / "out"
    out.mkdir()
    assert extract(source, out, 100, 100) == {"stops.txt"}
    assert [p.name for p in out.iterdir()] == ["stops.txt"]


def test_files_inside_one_folder_are_found(tmp_path):
    source = make_zip(tmp_path / "z.zip", ("feed-1/stops.txt", "x"), ("feed-1/a/trips.txt", "x"))
    out = tmp_path / "out"
    out.mkdir()
    assert extract(source, out, 100, 100) == {"stops.txt"}


@pytest.mark.parametrize(("per_file", "total"), [(999, 10_000), (10_000, 1_999)])
def test_zip_bomb_is_stopped(tmp_path, per_file, total):
    source = make_zip(tmp_path / "z.zip", ("stops.txt", "0" * 1000), ("trips.txt", "0" * 1000))
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(UnsafeZip, match="over the limit"):
        extract(source, out, per_file, total)


def test_not_a_zip(tmp_path):
    (tmp_path / "z.zip").write_text("<html>")
    with pytest.raises(UnsafeZip):
        extract(tmp_path / "z.zip", tmp_path, 100, 100)


def get(tmp_path, handler, url="https://ok.test/a.zip", limits=LIMITS):
    return download(url, tmp_path / "f", ALLOWED, limits, httpx.MockTransport(handler))


@pytest.mark.parametrize(
    "url",
    [
        "http://ok.test/a",
        "https://evil.test/a",
        "file:///etc/passwd",
        "https://ok.test@evil.test/a",
        "https://u:p@ok.test/a",
        "https://ok.test:8443/a",
    ],
)
def test_only_allowlisted_urls(tmp_path, url):
    with pytest.raises(DownloadError):
        get(tmp_path, lambda r: httpx.Response(200), url)


def test_redirect_off_the_allowlist_is_refused(tmp_path):
    def handler(request):
        assert request.url.host == "ok.test"
        return httpx.Response(302, headers={"location": "http://169.254.169.254/"})

    with pytest.raises(DownloadError, match="allowlist"):
        get(tmp_path, handler)


def test_download_size_cap(tmp_path):
    small = LIMITS.model_copy(update={"max_download_mb": 1})
    with pytest.raises(DownloadError, match="larger than"):
        get(tmp_path, lambda r: httpx.Response(200, content=b"0" * 1_000_001), limits=small)


def test_http_errors_and_timeouts_are_reported(tmp_path):
    with pytest.raises(DownloadError, match="HTTP 503"):
        get(tmp_path, lambda r: httpx.Response(503))

    def slow(request):
        raise httpx.ReadTimeout("slow")

    with pytest.raises(DownloadError, match="ReadTimeout"):
        get(tmp_path, slow)


def good(trips=10):
    b = Builder()
    b.every("1", "WK", "A", trips)
    return b


def replace(b, name, old, new):
    """Spoil one file by building the normal text first and then changing it."""
    path = io.BytesIO()
    b.zip(path)
    with zipfile.ZipFile(path) as z:
        text = z.read(name).decode()
    assert old in text
    b.files[name] = text.replace(old, new, 1)
    return b


@pytest.mark.parametrize(
    ("name", "old", "new", "message"),
    [
        ("stop_times.txt", "departure_time", "leaves", "missing departure_time"),
        ("stop_times.txt", "06:00:00,06:00:00", "06:00:00,6am", "bad departure_time"),
        ("stop_times.txt", "t0,", "ghost,", "unknown trip"),
        ("stop_times.txt", ",A,", ",ghost,", "unknown stop"),
        ("trips.txt", "1,WK", "ghost,WK", "unknown route"),
        ("trips.txt", "t1,", "t0,", "repeated trip_id"),
        ("stops.txt", "40.75", "0", "bad coordinates"),
        ("stops.txt", "40.75", "north", "bad coordinates"),
        ("calendar.txt", "20260630", "someday", "bad date"),
        ("calendar.txt", "20260630", "99991231", "range is too long"),
    ],
)
def test_bad_feeds_are_rejected(tmp_path, name, old, new, message):
    with pytest.raises(InvalidFeed, match=message):
        replace(good(), name, old, new).ingest(tmp_path)


def test_hostile_text_is_kept_as_data(tmp_path):
    b = good()
    b.stops["A"]["stop_name"] = '\'); DROP TABLE x;-- <script>, "q"'
    result = b.count(tmp_path, "A")
    assert result.routes[0].stop_name == '\'); DROP TABLE x;-- <script>, "q"'


def test_hostile_column_names_never_reach_sql(tmp_path):
    b = replace(good(), "stops.txt", "parent_station", "x': 'INT'}); DROP TABLE stops")
    b.ingest(tmp_path)


# Keeping the last good copy


@pytest.fixture
def store(tmp_path):
    feeds = load_feeds().model_copy(update={"feeds": {"test": FEED}})
    return Store(tmp_path / "feeds", feeds)


def fetch(builder, tmp_path):
    source = builder.zip(tmp_path / "source.zip")

    def copy(feed, target):
        shutil.copy(source, target)
        return Download(hashlib.sha256(source.read_bytes()).hexdigest(), None)

    return copy


def test_failed_update_keeps_the_last_good_copy(store, tmp_path):
    assert store.update("test", MONDAY, fetch(good(), tmp_path))["ok"]
    live, meta = store.folder("test"), store.meta("test")

    def down(feed, target):
        raise DownloadError("HTTP 503")

    broken = replace(good(11), "trips.txt", "1,WK", "ghost,WK")
    for bad in (down, fetch(broken, tmp_path), fetch(good(4), tmp_path)):
        attempt = store.update("test", MONDAY, bad)
        assert not attempt["ok"]
        assert store.folder("test") == live
        assert (live / "departures.parquet").exists()
    warning = f"latest update failed. Using the copy from {meta['downloaded_at'][:10]}"
    assert any(warning in w for w in store.warnings(MONDAY))
    assert not list((store.root / "test").glob(".staging-*"))


def test_good_update_replaces_the_copy_and_clears_the_warning(store, tmp_path):
    store.update("test", MONDAY, fetch(good(), tmp_path))
    first = store.folder("test")
    assert store.update("test", MONDAY, fetch(good(12), tmp_path))["ok"]
    assert store.folder("test") != first
    assert not any("failed" in w for w in store.warnings(MONDAY))


def test_missing_and_expired_agencies_are_always_listed(store, tmp_path):
    from datetime import date

    assert any("not counted: NJ Transit" in w for w in store.warnings(MONDAY))
    assert "Not loaded, so not counted: Test Transit." in store.warnings(MONDAY)
    store.update("test", MONDAY, fetch(good(), tmp_path))
    assert "Test Transit: this schedule ended on 2026-06-30." in store.warnings(date(2026, 7, 1))
