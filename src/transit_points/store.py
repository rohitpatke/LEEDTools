"""The transit feeds on disk. A new copy goes live only after it passes every check."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from datetime import date
from pathlib import Path

from .config import Feed, Feeds
from .download import Download, download
from .ingest import InvalidFeed, ingest
from .permissions import Permissions, load_permissions
from .safe_zip import extract
from .slot import Slot

# Raise this when the Parquet layout or the week choice changes, to force a rebuild.
FORMAT = 5
Fetch = Callable[[Feed, Path], Download]


class Store:
    def __init__(self, root: Path, feeds: Feeds, permissions: Permissions | None = None):
        self.root = root
        self.feeds = feeds
        self.permissions = load_permissions() if permissions is None else permissions

    def slot(self, feed_id: str) -> Slot:
        return Slot(self.root / feed_id)

    def folder(self, feed_id: str) -> Path | None:
        return self.slot(feed_id).folder()

    def meta(self, feed_id: str) -> dict | None:
        return self.slot(feed_id).meta()

    def loaded(self) -> dict[str, Path]:
        """The feeds that may be used and are here. A copy on disk alone is not enough."""
        refused = self.refused()
        return {
            f: folder for f in self.feeds.feeds if f not in refused and (folder := self.folder(f))
        }

    def refused(self) -> dict[str, str]:
        """The feeds whose terms keep them off, with the reason."""
        return {
            feed_id: why
            for feed_id, feed in self.feeds.feeds.items()
            if (why := self.permissions.refusal(feed_id, feed))
        }

    def unconfirmed(self) -> list[str]:
        """The feeds in use without published terms or a recorded permission."""
        return [f for f in self.loaded() if self.permissions.unconfirmed(f, self.feeds.feeds[f])]

    def warnings(self, today: date) -> list[str]:
        """Missing agencies, stale copies and failed updates. Shown on every result."""
        notes = [f"Not loaded, so not counted: {n.name} ({n.why})." for n in self.feeds.not_loaded]
        refused = self.refused()
        for feed_id, feed in self.feeds.feeds.items():
            if feed_id in refused:
                notes.append(f"Not loaded, so not counted: {feed.agency} ({refused[feed_id]}).")
                continue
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
        if names := [self.feeds.feeds[f].agency for f in self.unconfirmed()]:
            notes.append(
                "Permission not confirmed: no published terms were found for the schedules of "
                f"{', '.join(names)}. They are used here for education and demonstration only."
            )
        return notes

    def update(self, feed_id: str, reference: date, fetch: Fetch | None = None) -> dict:
        """Download, check and preprocess one feed, if its terms allow it."""
        feed, limits = self.feeds.feeds[feed_id], self.feeds.limits
        if why := self.permissions.refusal(feed_id, feed):
            return {"ok": False, "refused": True, "error": why}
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
