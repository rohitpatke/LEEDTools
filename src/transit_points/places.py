"""The walking network and subway entrances on disk."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

from . import entrances as entrance_data
from . import tiles as tile_data
from . import walk_build
from .config import Limits, Places
from .download import download
from .slot import InvalidData, Slot


class PlaceStore:
    def __init__(self, root: Path, places: Places, limits: Limits):
        self.places = places
        self.limits = limits
        self.walk = Slot(root / "walk")
        self.entrances = Slot(root / "entrances")
        self.tiles = Slot(root / "tiles")

    def _get(self, url: str, target: Path, max_mb: int):
        limits = self.limits.model_copy(update={"max_download_mb": max_mb})
        return download(url, target, self.places.allowed_hosts, limits)

    def update_walk(self, today: date, source: Path | None = None) -> dict:
        rules = self.places.osm

        def build(scratch: Path, built: Path) -> tuple[str, dict]:
            path, published = source, None
            if path is None:
                path = scratch / "map.osm.pbf"
                published = self._get(rules.url, path, rules.max_download_mb).last_modified
            with path.open("rb") as f:
                sha256 = hashlib.file_digest(f, "sha256").hexdigest()
            meta = walk_build.build_network(path, rules, built)
            previous = self.walk.meta()
            if previous and meta["segments"] < 0.5 * previous["segments"]:
                raise InvalidData("the walking network is less than half its previous size")
            meta |= {"url": rules.url, "sha256": sha256, "published": published}
            return f"{sha256[:12]}-f{walk_build.FORMAT}-{today:%Y%m%d}", meta

        return self.walk.update(build)

    def update_entrances(self, today: date) -> dict:
        rules = self.places.entrances

        def build(scratch: Path, built: Path) -> tuple[str, dict]:
            a = self._get(rules.url, scratch / "entrances.csv", rules.max_download_mb)
            b = self._get(rules.stations_url, scratch / "stations.csv", rules.max_download_mb)
            meta = entrance_data.build_entrances(
                scratch / "entrances.csv", scratch / "stations.csv", built, rules.min_rows
            )
            sha256 = hashlib.sha256(f"{a.sha256}{b.sha256}".encode()).hexdigest()
            meta |= {"url": rules.url, "sha256": sha256, "published": a.last_modified}
            return f"{sha256[:12]}-f{entrance_data.FORMAT}-{today:%Y%m%d}", meta

        return self.entrances.update(build)

    def update_tiles(self, today: date) -> dict:
        rules = self.places.tiles

        def build(scratch: Path, built: Path) -> tuple[str, dict]:
            got = self._get(rules.url, scratch / "map.zip", rules.max_download_mb)
            meta = tile_data.build_tiles(
                scratch / "map.zip", built, rules.max_unzipped_mb * 1_000_000
            )
            meta |= {"url": rules.url, "sha256": got.sha256, "published": got.last_modified}
            return f"{got.sha256[:12]}-f{tile_data.FORMAT}-{today:%Y%m%d}", meta

        return self.tiles.update(build)

    def map_file(self) -> Path | None:
        folder = self.tiles.folder()
        return folder / tile_data.NAME if folder else None

    def load_entrances(self) -> dict[str, dict[str, list]]:
        folder = self.entrances.folder()
        return json.loads((folder / "entrances.json").read_text("utf-8")) if folder else {}

    def warnings(self) -> list[str]:
        notes = [
            self.walk.failure_note("Walking network"),
            self.entrances.failure_note("Subway entrances"),
        ]
        if self.entrances.folder() is None:
            notes.append("Subway entrances are not loaded. Walks end at the station's map point.")
        return [n for n in notes if n]
