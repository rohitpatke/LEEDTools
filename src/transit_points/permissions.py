"""Decides which feeds this copy of the app may download and use.

The reviewed terms of every feed are in config/feeds.yaml. What the operator of one copy accepted is
private, so it is read from a file outside the repository: deployment/terms.yaml.
"""

from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from .config import Feed, Strict

TERMS_FILE = Path(__file__).resolve().parents[2] / "deployment" / "terms.yaml"


def today() -> date:
    return datetime.now(ZoneInfo("America/New_York")).date()


class Acceptance(Strict):
    """Terms that the operator accepted, or a permission that a source gave them."""

    version: str  # must be the version that feeds.yaml names
    accepted_on: date
    expires_on: date | None = None  # the last day it is good for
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
        accepted = self.accepted.get(feed_id)
        if accepted is None:
            if feed.terms.acceptance == "operator":
                return "whoever runs this copy of the app has not accepted its terms of use"
            return None
        if accepted.version != feed.terms.version:
            return "its terms of use changed and have to be accepted again"
        if accepted.expires_on and accepted.expires_on < today():
            return f"the recorded permission to use it ended on {accepted.expires_on}"
        return None

    def unconfirmed(self, feed_id: str, feed: Feed) -> bool:
        """True where the source publishes no terms, and nobody has recorded a permission."""
        return feed.terms.acceptance == "none_found" and feed_id not in self.accepted


def load_permissions(path: Path | None = None) -> Permissions:
    """A file that cannot be read or is not valid stops the app, rather than allowing everything."""
    path = path or Path(os.environ.get("TERMS_FILE") or TERMS_FILE)
    if not path.exists():
        return Permissions()
    return Permissions.model_validate(yaml.safe_load(path.read_text("utf-8")) or {})
