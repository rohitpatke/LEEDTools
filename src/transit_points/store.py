"""Keeps the last good copy of each feed and swaps in a new one only after it passes.

data/feeds/<feed>/<version>/   departures.parquet, routes.parquet, stops.parquet, meta.json
data/feeds/<feed>/current.json  which version is live
data/feeds/<feed>/last_attempt.json  outcome of the latest update, good or bad
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path

from .config import Feed, Feeds
from .download import Download, DownloadError, download
from .ingest import InvalidFeed, ingest
from .safe_zip import UnsafeZip, extract
from .weeks import NoRepresentativeWeek

# Raise this when the Parquet layout or the week choice changes, to force a rebuild.
FORMAT = 3
VERSION_NAME = re.compile(r"[0-9a-f]{12}-f\d+-\d{8}")
Fetch = Callable[[Feed, Path], Download]


def _write_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, default=str), "utf-8")
    os.replace(temporary, path)


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text("utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


class Store:
    def __init__(self, root: Path, feeds: Feeds):
        self.root = root
        self.feeds = feeds

    def folder(self, feed_id: str) -> Path | None:
        """Folder of the live version, or None if the feed was never loaded."""
        current = _read_json(self.root / feed_id / "current.json")
        if not current or not VERSION_NAME.fullmatch(current["version"]):
            return None
        folder = self.root / feed_id / current["version"]
        return folder if (folder / "meta.json").exists() else None

    def meta(self, feed_id: str) -> dict | None:
        folder = self.folder(feed_id)
        return _read_json(folder / "meta.json") if folder else None

    def last_attempt(self, feed_id: str) -> dict | None:
        return _read_json(self.root / feed_id / "last_attempt.json")

    def loaded(self) -> dict[str, Path]:
        return {f: folder for f in self.feeds.feeds if (folder := self.folder(f))}

    def warnings(self, today: date) -> list[str]:
        """Missing agencies, stale copies and failed updates. Shown on every result."""
        notes = [f"Not loaded, so not counted: {name}." for name in self.feeds.not_loaded]
        for feed_id, feed in self.feeds.feeds.items():
            meta, attempt = self.meta(feed_id), self.last_attempt(feed_id)
            if meta is None:
                notes.append(f"Not loaded, so not counted: {feed.agency}.")
                continue
            if attempt and not attempt["ok"]:
                notes.append(
                    f"{feed.agency}: the latest update failed. Using the copy from "
                    f"{meta['downloaded_at'][:10]}."
                )
            if date.fromisoformat(meta["coverage_end"]) < today:
                notes.append(f"{feed.agency}: this schedule ended on {meta['coverage_end']}.")
            notes += [f"{feed.agency}: {w}" for w in meta["warnings"]]
            if feed.note:
                notes.append(f"{feed.agency}: {feed.note}")
        return notes

    def update(self, feed_id: str, reference: date, fetch: Fetch | None = None) -> dict:
        """Download, check and preprocess one feed. A failure leaves the live copy alone."""
        feed, limits = self.feeds.feeds[feed_id], self.feeds.limits
        home = self.root / feed_id
        home.mkdir(parents=True, exist_ok=True)
        fetch = fetch or (
            lambda f, target: download(f.url, target, self.feeds.allowed_hosts, limits)
        )
        attempt = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "ok": False}
        staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=home))
        try:
            got = fetch(feed, staging / "feed.zip")
            version = f"{got.sha256[:12]}-f{FORMAT}-{reference:%Y%m%d}"
            raw, built = staging / "raw", staging / "built"
            raw.mkdir()
            built.mkdir()
            present = extract(
                staging / "feed.zip",
                raw,
                limits.max_file_mb * 1_000_000,
                limits.max_unzipped_mb * 1_000_000,
            )
            result = ingest(raw, present, feed, built, reference, limits.max_day_deviation)
            previous = self.meta(feed_id)
            floor = limits.min_trips_vs_last_good
            if previous and result.trips_in_week < floor * previous["trips_in_week"]:
                raise InvalidFeed(
                    f"only {result.trips_in_week} weekly trips, down from "
                    f"{previous['trips_in_week']} in the last good copy"
                )
            _write_json(
                built / "meta.json",
                asdict(result)
                | {
                    "feed": feed_id,
                    "agency": feed.agency,
                    "url": feed.url,
                    "sha256": got.sha256,
                    "published": got.last_modified,
                    "downloaded_at": attempt["at"],
                },
            )
            if (home / version).exists():
                shutil.rmtree(home / version)
            os.replace(built, home / version)
            _write_json(home / "current.json", {"version": version})
            attempt["ok"] = True
            attempt["version"] = version
            self._prune(home, keep=version)
        except (DownloadError, UnsafeZip, InvalidFeed, NoRepresentativeWeek, OSError) as error:
            attempt["error"] = f"{type(error).__name__}: {error}"
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        _write_json(home / "last_attempt.json", attempt)
        return attempt

    @staticmethod
    def _prune(home: Path, keep: str) -> None:
        """Keep the live version and the one before it."""
        others = sorted(
            (p for p in home.iterdir() if VERSION_NAME.fullmatch(p.name) and p.name != keep),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in others[1:]:
            shutil.rmtree(old, ignore_errors=True)
