"""Builds tiny made-up GTFS feeds for the tests."""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import date
from pathlib import Path

from transit_points.config import Feed, Terms, load_feeds, load_rules, load_settings
from transit_points.counter import NearbyStop, Result, count
from transit_points.ingest import Ingested, ingest
from transit_points.safe_zip import extract

# Monday of an ordinary week with no holiday near it.
MONDAY = date(2026, 5, 4)
FEED = Feed(
    agency="Test Transit",
    url="https://example.test/gtfs.zip",
    terms=Terms(
        url=None,
        version="none found",
        reviewed=date(2026, 5, 1),
        acceptance="none_found",
        commercial_use="not_stated",
        summary="Made up.",
    ),
    route_types={"1": "subway", "2": "commuter_rail", "3": "bus", "4": "ferry"},
    express_variants={"6X": "6"},
    sbs_suffix="+",
)
WEEK = {"WK": "1111100", "SA": "0000010", "SU": "0000001"}


def table(rows: list[dict]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def calendar(services: dict[str, str], start="20260401", end="20260630") -> str:
    days = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    return table(
        [
            {
                "service_id": s,
                **dict(zip(days, flags, strict=True)),
                "start_date": start,
                "end_date": end,
            }
            for s, flags in services.items()
        ]
    )


class Builder:
    def __init__(self, services: dict[str, str] | None = None):
        self.files = {"calendar.txt": calendar(services or WEEK)}
        self.routes: dict[str, str] = {}
        self.stops: dict[str, dict] = {}
        self.trips: list[dict] = []
        self.times: list[dict] = []

    def stop(self, stop_id: str, parent: str = "") -> None:
        self.stops.setdefault(
            stop_id,
            {
                "stop_id": stop_id,
                "stop_name": f"Stop {stop_id}",
                "stop_lat": "40.75",
                "stop_lon": "-73.98",
                "parent_station": parent,
            },
        )

    def trip(
        self, route: str, service: str, calls: list[tuple], direction="0", kind="3", block=""
    ) -> str:
        """calls: (stop_id, "HH:MM:SS") or (stop_id, time, pickup_type, drop_off_type)."""
        self.routes[route] = kind
        trip_id = f"t{len(self.trips)}"
        self.trips.append(
            {
                "route_id": route,
                "service_id": service,
                "trip_id": trip_id,
                "direction_id": direction,
                "block_id": block,
            }
        )
        for i, (stop_id, time, *types) in enumerate(calls):
            self.stop(stop_id)
            pickup, drop_off = types or ("0", "0")
            self.times.append(
                {
                    "trip_id": trip_id,
                    "arrival_time": time,
                    "departure_time": time,
                    "stop_id": stop_id,
                    "stop_sequence": i + 1,
                    "pickup_type": pickup,
                    "drop_off_type": drop_off,
                }
            )
        return trip_id

    def every(self, route: str, service: str, stop: str, n: int, direction="0", kind="3") -> None:
        """n boardable trips a minute apart from 06:00, each ending at a stop far away."""
        for i in range(n):
            secs = 6 * 3600 + i * 60
            time = f"{secs // 3600:02}:{secs % 3600 // 60:02}:00"
            self.trip(
                route, service, [(stop, time), (f"end{direction}", "30:00:00")], direction, kind
            )

    def zip(self, path: Path) -> Path:
        files = {
            "routes.txt": table(
                [
                    {"route_id": r, "route_short_name": r, "route_type": k}
                    for r, k in self.routes.items()
                ]
            ),
            "stops.txt": table(list(self.stops.values())),
            "trips.txt": table(self.trips),
            "stop_times.txt": table(self.times),
        } | self.files
        with zipfile.ZipFile(path, "w") as z:
            for name, text in files.items():
                z.writestr(name, text)
        return path

    def ingest(self, tmp: Path, reference=MONDAY, feed=FEED) -> tuple[Path, Ingested]:
        raw, out = tmp / "raw", tmp / "out"
        raw.mkdir(parents=True)
        out.mkdir()
        present = extract(self.zip(tmp / "feed.zip"), raw, 10**8, 10**8)
        limit = load_feeds().limits.max_day_deviation
        return out, ingest(raw, present, feed, out, reference, limit)

    def count(
        self, tmp: Path, *stops: str | tuple[str, float], version="v5", feed=None, **settings
    ) -> Result:
        source = FEED.model_copy(update=feed or {})
        folder, _ = self.ingest(tmp, feed=source)
        near = [NearbyStop("test", *([s] if isinstance(s, str) else s)) for s in stops]
        return count(
            near,
            {"test": folder},
            {"test": source},
            version,
            load_rules(),
            load_settings().with_values(**settings),
        )
