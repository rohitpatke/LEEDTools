"""Subway entrances from data.ny.gov: where a walk to a station ends."""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

from .slot import InvalidData

FORMAT = 1
ENTRANCE_COLUMNS = {
    "gtfs_stop_id",
    "complex_id",
    "entrance_type",
    "entry_allowed",
    "entrance_latitude",
    "entrance_longitude",
}


class InvalidEntrances(InvalidData):
    pass


def _rows(path: Path, needed: set[str]) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        if missing := needed - set(reader.fieldnames or ()):
            raise InvalidEntrances(f"missing {', '.join(sorted(missing))}")
        return list(reader)


def build_entrances(entrances: Path, stations: Path, out: Path, min_rows: int) -> dict:
    """Write entrances.json: for each GTFS station, its own entrances and its complex's."""
    rows = _rows(entrances, ENTRANCE_COLUMNS)
    if len(rows) < min_rows:
        raise InvalidEntrances(f"only {len(rows)} entrances")
    own, by_complex = defaultdict(list), defaultdict(list)
    for row in rows:
        if row["entry_allowed"].strip().upper() != "YES":
            continue  # exit only
        try:
            lat, lon = float(row["entrance_latitude"]), float(row["entrance_longitude"])
        except ValueError as error:
            raise InvalidEntrances("an entrance has bad coordinates") from error
        if not (40.4 < lat < 41 and -74.3 < lon < -73.6):
            raise InvalidEntrances("an entrance is outside New York City")
        spot = [lat, lon, row["entrance_type"].strip()[:40]]
        # Shared entrances list several stations, as in "718; R09".
        for station in row["gtfs_stop_id"].split(";"):
            own[station.strip()].append(spot)
        by_complex[row["complex_id"].strip()].append(spot)
    in_complex = {
        r["gtfs_stop_id"].strip(): r["complex_id"].strip()
        for r in _rows(stations, {"gtfs_stop_id", "complex_id"})
    }
    result = {
        station: {
            "own": own.get(station, []),
            "complex": by_complex.get(in_complex.get(station, ""), own.get(station, [])),
        }
        for station in sorted(own.keys() | in_complex.keys())
    }
    (out / "entrances.json").write_text(json.dumps(result), "utf-8")
    return {"entrances": len(rows), "stations": len(result)}
