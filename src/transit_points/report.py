"""The PDF report, built only from the server's stored result.

WeasyPrint advises limiting time, memory and file access, so each report is made in a separate
process that is stopped if it uses too much. That process refuses every fetch, remote or local.
"""

from __future__ import annotations

import json
import os
import re
import resource
import subprocess
import sys
import threading
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

from .config import load_modes
from .counter import DAYS

TIMEOUT_S = 60
MEMORY_BYTES = 2_000_000_000
WAIT_S = 30  # how long a request waits for its turn
TEMPLATES = Path(__file__).parent / "templates"


class ReportError(Exception):
    pass


class Busy(ReportError):
    pass


class Renderer:
    def __init__(self, at_once: int = 2, timeout_s: float = TIMEOUT_S, wait_s: float = WAIT_S):
        self._turns = threading.BoundedSemaphore(at_once)
        self.timeout_s, self.wait_s = timeout_s, wait_s

    def render(self, result: dict, tiles: Path | None) -> bytes:
        if not self._turns.acquire(timeout=self.wait_s):
            raise Busy
        try:
            job = json.dumps({"result": result, "tiles": str(tiles) if tiles else None})
            done = subprocess.run(  # noqa: S603
                [sys.executable, "-I", "-m", "transit_points.report"],
                input=job.encode(),
                capture_output=True,
                timeout=self.timeout_s,
                # Nothing secret from the server's environment is passed on.
                env={k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG")},
            )
        except subprocess.TimeoutExpired:
            raise ReportError("timed out") from None
        finally:
            self._turns.release()
        if done.returncode or not done.stdout.startswith(b"%PDF-"):
            raise ReportError(f"exit code {done.returncode}")
        return done.stdout


# Everything below runs in the separate process.


def day(iso: str) -> str:
    d = date.fromisoformat(iso[:10])
    return f"{d:%b} {d.day}, {d.year}"


def day_and_time(iso: str) -> str:
    t = datetime.fromisoformat(iso)
    return f"{day(iso)}, {t.hour % 12 or 12}:{t:%M %p} New York time"


def any_date(text: str | None) -> str:
    """Published dates are plain dates or HTTP dates, depending on the source."""
    if not text:
        return "Not stated"
    if re.match(r"\d{4}-\d\d-\d\d", text):
        return day(text)
    try:
        return day(parsedate_to_datetime(text).date().isoformat())
    except ValueError:
        return text


def plural(n: int, one: str) -> str:
    return f"{n:,} {one}{'' if n == 1 else 's'}"


def hour_name(hour: int) -> str:
    return f"{hour % 12 or 12} {'AM' if hour < 12 else 'PM'}"


def grid(weekday: list[int], weekend: list[int]) -> list[tuple[str, str, str]]:
    """Hours down, minutes across. Hours with no service on either day are left out."""
    rows = []
    for hour in range(24):
        cells = [
            " ".join(f"{t % 3600 // 60:02}" for t in sorted(times) if t // 3600 == hour)
            for times in (weekday, weekend)
        ]
        if any(cells):
            rows.append((hour_name(hour), *cells))
    return rows


def group_excluded(excluded: list[dict]) -> list[dict]:
    """One row per stop and reason, listing the routes it applies to."""
    groups: dict[tuple, dict] = {}
    for e in excluded:
        # "route X is already counted at Y" differs only by the route, which has its own column.
        reason = e["reason"].replace(f"route {e['route']} is already", "already")
        key = e["agency"], e["mode"], e["stop"], e["walk_mi"], reason
        groups.setdefault(key, e | {"reason": reason, "routes": []})["routes"].append(e["route"])
    return sorted(groups.values(), key=lambda g: (g["walk_mi"] is None, g["walk_mi"] or 0))


def feed_dates(data: list[dict]) -> str:
    """Compact enough for the foot of every page."""
    weeks: dict[tuple[str, str], list[str]] = {}
    for d in data:
        if d.get("week_of"):
            weeks.setdefault((d["week_of"], d["downloaded"]), []).append(d["name"])
    return " ".join(
        f"Week of {day(week)}, downloaded {day(got)}: {'; '.join(names)}."
        for (week, got), names in sorted(weeks.items())
    )


def build_html(result: dict, tiles: Path | None) -> str:
    from jinja2 import Environment, FileSystemLoader, StrictUndefined
    from markupsafe import Markup

    from . import report_map

    modes = load_modes()
    env = Environment(
        loader=FileSystemLoader(TEMPLATES),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )

    def icon(mode: str, size: float = 9) -> Markup:
        # The label is written out in the legend; "alt" text comes from the hidden label.
        drawing = report_map.icon(modes, mode, 24, "#1c1f22")
        return Markup('<svg class="icon" width="{0}pt" height="{0}pt" viewBox="0 0 24 24">').format(
            size
        ) + Markup(drawing + "</svg>")  # noqa: S704

    env.globals |= {
        "icon": icon,
        "modes": modes,
        "marks": report_map,
        "Markup": Markup,
        "grid": grid,
        "plural": plural,
    }
    env.filters |= {"day": day, "any_date": any_date, "miles": lambda n: f"{n:.3f} mi"}
    score = result["score"]
    weeks = {d["name"]: d["week_of"] for d in result["data"] if d.get("week_of")}

    def service_date(agency: str, name: str) -> str:
        monday = date.fromisoformat(weeks[agency])
        return day((monday + timedelta(days=DAYS.index(name))).isoformat())

    used = {r["mode"] for r in [*result["routes"], *result["excluded"]]}
    return env.get_template("report.html").render(
        r=result,
        score=score,
        generated=day_and_time(result["generated_at"]),
        feeds=feed_dates(result["data"]),
        map=report_map.draw(result, modes, tiles),
        has_streets=tiles is not None,
        keys=report_map.map_keys(result),
        used_modes=[m for m in modes if m in used],
        excluded=group_excluded(result["excluded"]),
        service_date=service_date,
    )


def write_pdf(html: str) -> bytes:
    from weasyprint import HTML
    from weasyprint.urls import FatalURLFetchingError, URLFetcher

    class NoFetching(URLFetcher):
        def fetch(self, url, headers=None):
            raise FatalURLFetchingError("the report may not load anything")

    return HTML(string=html, url_fetcher=NoFetching(), base_url=None).write_pdf(pdf_tags=True)


def main() -> None:
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
    resource.setrlimit(resource.RLIMIT_CPU, (TIMEOUT_S, TIMEOUT_S + 5))
    job = json.load(sys.stdin.buffer)
    pdf = write_pdf(build_html(job["result"], Path(job["tiles"]) if job["tiles"] else None))
    sys.stdout.buffer.write(pdf)


if __name__ == "__main__":
    main()
