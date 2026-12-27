"""Heavy load, the update schedule, and failures nobody planned for."""

import asyncio
import logging
import threading
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fake_city import SECRET, build
from fastapi.testclient import TestClient

from transit_points import download, schedule
from transit_points.api import create_app
from transit_points.config import load_feeds
from transit_points.slot import Slot
from transit_points.turns import Busy, Turns

NOW = datetime(2026, 5, 10, 12, tzinfo=UTC)
VERSION = "0123456789ab-f1-20260510"


def test_turns_refuse_at_once_when_the_queue_is_full():
    turns = Turns(at_once=1, waiting=1, wait_s=5)
    entered, leave, waited = threading.Event(), threading.Event(), []

    def hold():
        with turns.turn():
            entered.set()
            leave.wait(5)

    def wait():
        with turns.turn():
            waited.append(True)

    first = threading.Thread(target=hold)
    first.start()
    entered.wait(5)
    second = threading.Thread(target=wait)
    second.start()
    while turns._queue._value:  # until the second one is waiting
        pass
    with pytest.raises(Busy), turns.turn():
        pass
    leave.set()
    first.join(5)
    second.join(5)
    assert waited == [True]
    with turns.turn():  # everything was given back
        pass


def test_a_busy_server_says_so(tmp_path):
    calculator = build(tmp_path)
    calculator.turns = Turns(at_once=1, waiting=0, wait_s=0.01)
    client = TestClient(create_app(calculator))
    with calculator.turns.turn():
        response = client.post("/api/calculate", json={"version": "v5", "address": SECRET})
    assert '"code": "busy"' in response.text.splitlines()[-1]


def test_unplanned_errors_keep_headers_and_hide_details(tmp_path, monkeypatch, caplog):
    calculator = build(tmp_path)

    def broken(text):
        raise RuntimeError(f"cannot read {text}")

    monkeypatch.setattr(calculator.geocoder, "suggest", broken)
    response = TestClient(create_app(calculator)).post("/api/suggest", json={"text": SECRET})
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "unexpected"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "request failed: RuntimeError at test_operations.py" in caplog.text
    assert SECRET not in caplog.text and SECRET not in response.text


@pytest.mark.parametrize("content_type", ["text/plain", "application/x-www-form-urlencoded", ""])
def test_other_sites_cannot_send_requests(tmp_path, content_type):
    # Browsers let any site send these types, but ask first before sending JSON.
    client = TestClient(create_app(build(tmp_path)))
    body = '{"version": "v5", "address": "1 TEST STREET"}'
    response = client.post("/api/calculate", content=body, headers={"Content-Type": content_type})
    assert response.status_code == 422
    allowed = client.options(
        "/api/calculate",
        headers={"Origin": "https://other.test", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in allowed.headers


# The schedule


def loaded(home, at) -> Slot:
    slot = Slot(home)
    assert slot.update(lambda scratch, built: (VERSION, {}))["ok"]
    (home / VERSION / "meta.json").write_text(f'{{"downloaded_at": "{at.isoformat()}"}}')
    started(home, at)
    return slot


def started(home, at) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "last_start.json").write_text(f'{{"at": "{at.isoformat()}"}}')


@pytest.mark.parametrize(("age", "due"), [
    (timedelta(hours=23, minutes=59), False), (timedelta(hours=24), True),
])  # fmt: skip
def test_due_after_a_day(tmp_path, age, due):
    assert schedule.is_due(loaded(tmp_path, NOW - age), schedule.DAILY, NOW) is due


def test_a_failed_or_killed_update_waits_an_hour(tmp_path):
    slot = loaded(tmp_path, NOW - timedelta(days=2))
    assert schedule.is_due(slot, schedule.DAILY, NOW)
    started(tmp_path, NOW - timedelta(minutes=59))
    assert not schedule.is_due(slot, schedule.DAILY, NOW)
    started(tmp_path, NOW - timedelta(minutes=60))
    assert schedule.is_due(slot, schedule.DAILY, NOW)


def test_a_first_download_is_tried_again_sooner(tmp_path):
    slot = Slot(tmp_path)
    assert schedule.is_due(slot, schedule.DAILY, NOW)
    started(tmp_path, NOW - timedelta(minutes=9))
    assert not schedule.is_due(slot, schedule.DAILY, NOW)
    started(tmp_path, NOW - timedelta(minutes=10))
    assert schedule.is_due(slot, schedule.DAILY, NOW)


@pytest.mark.parametrize("failures", [2, 9])
def test_a_server_that_does_not_answer_is_tried_again(tmp_path, monkeypatch, failures):
    waits, tries = [], []
    monkeypatch.setattr(download.time, "sleep", waits.append)

    def answer(request):
        tries.append(request)
        if len(tries) <= failures:
            raise httpx.ConnectTimeout("timed out")
        return httpx.Response(200, content=b"data")

    def go():
        return download.download(
            "https://example.org/a.zip",
            tmp_path / "a.zip",
            {"example.org": ["https"]},
            load_feeds().limits,
            httpx.MockTransport(answer),
        )

    if failures == 2:
        go()
        assert (tmp_path / "a.zip").read_bytes() == b"data" and waits == [5, 20]
    else:
        with pytest.raises(download.DownloadError, match="ConnectTimeout"):
            go()
        assert len(tries) == 4


def test_everything_is_scheduled_and_one_crash_stops_nothing(tmp_path, monkeypatch, capsys):
    ran = []

    def run(command, timeout):
        ran.append(command[-1])
        if command[-1] == "walk":
            raise schedule.subprocess.TimeoutExpired(command, timeout)
        return schedule.subprocess.CompletedProcess(command, -11 if len(ran) == 1 else 0)

    monkeypatch.setattr(schedule.subprocess, "run", run)
    feeds = load_feeds()
    schedule.run_due(tmp_path, feeds, NOW)
    assert ran == [*feeds.feeds, "walk", "entrances", "tiles"]
    assert "signal 11" in (out := capsys.readouterr().out) and "walk: FAILED" in out


def test_any_error_keeps_the_last_good_copy(tmp_path):
    slot = loaded(tmp_path, NOW)
    (tmp_path / ".staging-old").mkdir()

    def crash(scratch, built):
        raise KeyError("surprise")

    attempt = slot.update(crash)
    assert not attempt["ok"] and "KeyError" in attempt["error"]
    assert slot.folder().name == VERSION
    assert "latest update failed" in slot.failure_note("X")
    assert not list(tmp_path.glob(".staging-*"))


def test_two_updates_of_one_source_do_not_mix(tmp_path):
    slot = Slot(tmp_path)

    def build_twice(scratch, built):
        assert slot.update(lambda s, b: (VERSION, {}))["error"].startswith("another update")
        return VERSION, {}

    assert slot.update(build_twice)["ok"]


def test_httpx_does_not_log_addresses():
    assert logging.getLogger("httpx").level >= logging.WARNING


def test_a_visitor_leaving_mid_request_is_not_an_error(tmp_path, caplog):
    app, sent = create_app(build(tmp_path)), []
    scope = {
        "type": "http", "method": "POST", "path": "/api/calculate", "query_string": b"",
        "headers": [(b"content-type", b"application/json")], "client": ("127.0.0.1", 1),
        "http_version": "1.1", "scheme": "http", "server": ("localhost", 80), "root_path": "",
    }  # fmt: skip

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    assert sent == [] and caplog.text == ""
