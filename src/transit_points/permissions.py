"""Decides which feeds this copy of the app may download and use.

The reviewed terms of every feed are in config/feeds.yaml. What the operator of one copy accepted is
private, so it is read from a file outside the repository: deployment/terms.yaml.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import yaml

from .config import Feed, Strict

TERMS_FILE = Path(__file__).resolve().parents[2] / "deployment" / "terms.yaml"


class Acceptance(Strict):
    version: str  # must be the version that feeds.yaml names
    accepted_on: date
    accepted_by: str
    permitted_use: str


class Permissions(Strict):
    turned_off: list[str] = []
    accepted: dict[str, Acceptance] = {}

    def refusal(self, feed_id: str, feed: Feed) -> str | None:
        """Why this feed may not be used, or None if it may."""
        if feed_id in self.turned_off:
            return "turned off by whoever runs this copy of the app"
        if feed.terms.reviewed is None:
            return "its terms of use have not been reviewed"
        if feed.terms.acceptance != "operator":
            return None
        accepted = self.accepted.get(feed_id)
        if accepted is None:
            return "whoever runs this copy of the app has not accepted its terms of use"
        if accepted.version != feed.terms.version:
            return "its terms of use changed and have to be accepted again"
        return None


def load_permissions(path: Path | None = None) -> Permissions:
    """A file that cannot be read or is not valid stops the app, rather than allowing everything."""
    path = path or Path(os.environ.get("TERMS_FILE") or TERMS_FILE)
    if not path.exists():
        return Permissions()
    return Permissions.model_validate(yaml.safe_load(path.read_text("utf-8")) or {})
