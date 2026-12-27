"""Keeps the data fresh: transit schedules every day, maps and entrances every week."""

from __future__ import annotations

import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .config import Feeds
from .permissions import load_permissions
from .slot import Slot

DAILY, WEEKLY = timedelta(days=1), timedelta(days=7)
RETRY = timedelta(hours=1)
RETRY_FIRST = timedelta(minutes=10)  # while there is no copy at all, as on a new server
CHECK_S = 300
STOP_AFTER_S = 3600
PLACES = ("walk", "entrances", "tiles")  # after the feeds, so the site opens with all of them


def slots(data: Path, feeds: Feeds) -> dict[str, tuple[Slot, timedelta]]:
    """Everything to keep fresh. Feeds that their terms keep off are left alone."""
    permissions = load_permissions()
    allowed = [f for f, feed in feeds.feeds.items() if not permissions.refusal(f, feed)]
    return {f: (Slot(data / "feeds" / f), DAILY) for f in allowed} | {
        p: (Slot(data / "places" / p), WEEKLY) for p in PLACES
    }


def is_due(slot: Slot, every: timedelta, now: datetime) -> bool:
    """Due when the live copy is old enough, but never sooner than RETRY after the last start."""
    started = slot.last_start()
    meta = slot.meta()
    if started and now - started < (RETRY if meta else RETRY_FIRST):
        return False
    return meta is None or now - datetime.fromisoformat(meta["downloaded_at"]) >= every


def run_due(data: Path, feeds: Feeds, now: datetime | None = None) -> list[str]:
    """Each update runs in its own process, so a crash on a bad file cannot stop the schedule."""
    due = [n for n, (s, every) in slots(data, feeds).items() if is_due(s, every, now or _now())]
    for name in due:
        command = [sys.executable, "-m", "transit_points.cli", "--data", str(data)]
        try:
            done = subprocess.run([*command, "update", "--only", name], timeout=STOP_AFTER_S)  # noqa: S603
            if done.returncode < 0:
                print(f"{name}: FAILED, stopped by signal {-done.returncode}.", flush=True)
        except subprocess.TimeoutExpired:
            print(f"{name}: FAILED, took too long.", flush=True)
    return due


def _now() -> datetime:
    return datetime.now(UTC)


def run_forever(data: Path, feeds: Feeds) -> None:
    while True:
        run_due(data, feeds)
        time.sleep(CHECK_S)
