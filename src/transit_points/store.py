"""The transit feeds on disk. A new copy goes live only after it passes every check."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from datetime import date
from pathlib import Path

from .config import Feed, Feeds
from .download import Download, download
from .ingest import InvalidFeed, ingest
from .safe_zip import extract
from .slot import Slot

# Raise this when the Parquet layout or the week choice changes, to force a rebuild.
FORMAT = 5
Fetch = Callable[[Feed, Path], Download]


class Store:
    def __init__(self, root: Path, feeds: Feeds):
        self.root = root
        self.feeds = feeds

    def slot(self, feed_id: str) -> Slot:
        return Slot(self.root / feed_id)

    def folder(self, feed_id: str) -> Path | None:
        return self.slot(feed_id).folder()

    def meta(self, feed_id: str) -> dict | None:
        return self.slot(feed_id).meta()

    def loaded(self) -> dict[str, Path]:
        return {f: folder for f in self.feeds.feeds if (folder := self.folder(f))}

    def warnings(self, today: date) -> list[str]:
        """Missing agencies, stale copies and failed updates. Shown on every result."""
        notes = [f"Not loaded, so not counted: {n.name} ({n.why})." for n in self.feeds.not_loaded]
        for feed_id, feed in self.feeds.feeds.items():
            meta = self.meta(feed_id)
            if meta is None:
                notes.append(f"Not loaded, so not counted: {feed.agency}.")
                continue
            if note := self.slot(feed_id).failure_note(feed.agency):
                notes.append(note)
            if date.fromisoformat(meta["coverage_end"]) < today:
                notes.append(f"{feed.agency}: this schedule ended on {meta['coverage_end']}.")
            notes += [f"{feed.agency}: {w}" for w in meta["warnings"]]
            if feed.note:
                notes.append(f"{feed.agency}: {feed.note}")
        return notes

    def update(self, feed_id: str, reference: date, fetch: Fetch | None = None) -> dict:
        """Download, check and preprocess one feed."""
        feed, limits = self.feeds.feeds[feed_id], self.feeds.limits
        fetch = fetch or (
            lambda f, target: download(f.url, target, self.feeds.allowed_hosts, limits)
        )

        def build(scratch: Path, built: Path) -> tuple[str, dict]:
            got = fetch(feed, scratch / "feed.zip")
            raw = scratch / "raw"
            raw.mkdir()
            present = extract(
                scratch / "feed.zip",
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
            return f"{got.sha256[:12]}-f{FORMAT}-{reference:%Y%m%d}", asdict(result) | {
                "feed": feed_id,
                "agency": feed.agency,
                "url": feed.url,
                "sha256": got.sha256,
                "published": got.last_modified,
            }

        return self.slot(feed_id).update(build)
