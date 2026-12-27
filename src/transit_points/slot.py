"""One piece of downloaded data on disk: the live version, and safe replacement of it.

<home>/<version>/          the files, plus meta.json
<home>/current.json        which version is live
<home>/last_attempt.json   outcome of the latest update, good or bad
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from .download import DownloadError
from .safe_zip import UnsafeZip
from .weeks import NoRepresentativeWeek

VERSION_NAME = re.compile(r"[0-9a-f]{12}-f\d+-\d{8}")


class InvalidData(Exception):
    """The download arrived but failed a check."""


# Given a scratch folder and the folder to fill, returns the version name and its metadata.
Build = Callable[[Path, Path], tuple[str, dict]]


def _write_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, default=str), "utf-8")
    os.replace(temporary, path)


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text("utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


class Slot:
    def __init__(self, home: Path):
        self.home = home

    def folder(self) -> Path | None:
        """Folder of the live version, or None if nothing was ever loaded."""
        current = _read_json(self.home / "current.json")
        if not current or not VERSION_NAME.fullmatch(current["version"]):
            return None
        folder = self.home / current["version"]
        return folder if (folder / "meta.json").exists() else None

    def meta(self) -> dict | None:
        folder = self.folder()
        return _read_json(folder / "meta.json") if folder else None

    def last_attempt(self) -> dict | None:
        return _read_json(self.home / "last_attempt.json")

    def failure_note(self, name: str) -> str | None:
        meta, attempt = self.meta(), self.last_attempt()
        if meta and attempt and not attempt["ok"]:
            return (
                f"{name}: the latest update failed. Using the copy from "
                f"{meta['downloaded_at'][:10]}."
            )
        return None

    def update(self, build: Build) -> dict:
        """Build a new version and make it live. A failure leaves the live version alone."""
        self.home.mkdir(parents=True, exist_ok=True)
        attempt = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "ok": False}
        staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=self.home))
        try:
            scratch, built = staging / "scratch", staging / "built"
            scratch.mkdir()
            built.mkdir()
            version, meta = build(scratch, built)
            _write_json(built / "meta.json", meta | {"downloaded_at": attempt["at"]})
            target = self.home / version
            if target.exists():
                shutil.rmtree(target)
            os.replace(built, target)
            _write_json(self.home / "current.json", {"version": version})
            attempt |= {"ok": True, "version": version}
            self._prune(keep=version)
        except (DownloadError, UnsafeZip, InvalidData, NoRepresentativeWeek, OSError) as error:
            attempt["error"] = f"{type(error).__name__}: {error}"
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        _write_json(self.home / "last_attempt.json", attempt)
        return attempt

    def _prune(self, keep: str) -> None:
        """Keep the live version and the one before it."""
        others = sorted(
            (p for p in self.home.iterdir() if VERSION_NAME.fullmatch(p.name) and p.name != keep),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in others[1:]:
            shutil.rmtree(old, ignore_errors=True)
