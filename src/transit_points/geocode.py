"""NYC GeoSearch: suggestions while typing, and turning an address into one point."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from .config import Geosearch, Places
from .download import USER_AGENT, check_url

WORDS = {
    "AV": "AVENUE", "AVE": "AVENUE", "B'WAY": "BROADWAY", "BWAY": "BROADWAY", "BL": "BOULEVARD",
    "BLVD": "BOULEVARD", "CT": "COURT", "DR": "DRIVE", "E": "EAST", "EXPY": "EXPRESSWAY",
    "HWY": "HIGHWAY", "LA": "LANE", "LN": "LANE", "N": "NORTH", "PKWY": "PARKWAY", "PL": "PLACE",
    "PLZ": "PLAZA", "RD": "ROAD", "S": "SOUTH", "SQ": "SQUARE", "ST": "STREET",
    "TER": "TERRACE", "TERR": "TERRACE", "TPKE": "TURNPIKE", "W": "WEST",
    "FIRST": "1", "SECOND": "2", "THIRD": "3", "FOURTH": "4", "FIFTH": "5", "SIXTH": "6",
    "SEVENTH": "7", "EIGHTH": "8", "NINTH": "9", "TENTH": "10", "ELEVENTH": "11",
    "TWELFTH": "12",
}  # fmt: skip
BOROUGHS = {
    "MANHATTAN": "Manhattan", "BROOKLYN": "Brooklyn", "QUEENS": "Queens", "BRONX": "Bronx",
    "THE BRONX": "Bronx", "STATEN ISLAND": "Staten Island",
}  # fmt: skip
PLACE_ID = re.compile(r"nycpad:[a-z]{1,20}:[0-9]{1,12}")


class GeocodeError(Exception):
    """code is one of the error codes in errors.py."""

    def __init__(self, code: str, matches: list[Place] | None = None):
        super().__init__(code)
        self.code = code
        self.matches = matches or []


@dataclass(frozen=True)
class Place:
    place_id: str
    label: str
    borough: str
    lat: float
    lon: float


def normalize(text: str) -> str:
    """'350 Fifth Ave.' and '350 5 AVENUE' become the same string."""
    words = re.sub(r"[^\w'\- ]", " ", text.upper()).split()
    words = [re.sub(r"^(\d+)(ST|ND|RD|TH)$", r"\1", w) for w in words]
    return " ".join(WORDS.get(w, w) for w in words)


def _nice(text: str) -> str:
    return " ".join(w if any(c.isdigit() for c in w) else w.capitalize() for w in text.split())


def _place(feature: dict) -> Place | None:
    try:
        p = feature["properties"]
        lon, lat = (float(c) for c in feature["geometry"]["coordinates"][:2])
        borough, gid, name = str(p["borough"]), str(p["gid"]), str(p["name"])
        if not PLACE_ID.fullmatch(gid) or not (40.4 < lat < 41 and -74.3 < lon < -73.6):
            return None
        postcode = re.sub(r"\D", "", str(p.get("postalcode") or ""))[:5]
        name = _nice(normalize(name))[:120]
        label = f"{name}, {borough[:20]}, NY {postcode}".strip()
        return Place(gid, label, borough[:20], lat, lon)
    except (KeyError, TypeError, ValueError):
        return None


def _distinct(places: list[Place | None]) -> list[Place]:
    """GeoSearch lists spellings of one address separately, such as B'WAY and BROADWAY."""
    seen: dict[str, Place] = {}
    for place in places:
        if place:
            seen.setdefault(place.label, place)
    return list(seen.values())


class Geocoder:
    def __init__(self, places: Places, transport: httpx.BaseTransport | None = None):
        self.rules: Geosearch = places.geosearch
        self.allowed = places.allowed_hosts
        check_url(self.rules.base_url, self.allowed)
        self.client = httpx.Client(
            timeout=self.rules.timeout_s,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
            transport=transport,
            limits=httpx.Limits(max_connections=10),
        )

    def _get(self, endpoint: str, params: dict) -> dict:
        cap = self.rules.max_response_kb * 1000
        try:
            url = f"{self.rules.base_url}/{endpoint}"
            assert urlsplit(url).hostname in self.allowed
            with self.client.stream("GET", url, params=params) as response:
                if response.status_code != 200:
                    raise GeocodeError("address_search_down")
                body = b""
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > cap:
                        raise GeocodeError("address_search_down")
            data = json.loads(body)
            if not isinstance(data, dict) or not isinstance(data.get("features"), list):
                raise GeocodeError("address_search_down")
            return data
        except (httpx.HTTPError, ValueError):
            # The original error can contain the address, so it is dropped on purpose.
            raise GeocodeError("address_search_down") from None

    def suggest(self, text: str) -> list[Place]:
        data = self._get("autocomplete", {"text": text})
        return _distinct([_place(f) for f in data["features"]])[:8]

    def by_id(self, place_id: str) -> Place:
        if not PLACE_ID.fullmatch(place_id):
            raise GeocodeError("address_not_found")
        found = _distinct([_place(f) for f in self._get("place", {"ids": place_id})["features"]])
        if not found or found[0].place_id != place_id:
            raise GeocodeError("address_not_found")
        return found[0]

    def find(self, text: str) -> Place:
        """The one place this text names.

        GeoSearch answers even when nothing matches, with other buildings on a similar street, so
        the house number and street must really be the ones that were typed.
        """
        data = self._get("search", {"text": text, "size": 40})
        parsed = (data.get("geocoding") or {}).get("query", {}).get("parsed_text") or {}
        region = str(parsed.get("region") or "").upper()
        if region and region not in ("NY", "NEW YORK", "N.Y.", "NEW YORK STATE"):
            raise GeocodeError("outside_nyc")
        number, street = parsed.get("housenumber"), parsed.get("street")
        borough = BOROUGHS.get(str(parsed.get("locality") or "").upper())
        postcode = str(parsed.get("postcode") or "")
        matches = []
        for feature in data["features"]:
            p = feature.get("properties") if isinstance(feature, dict) else None
            if not isinstance(p, dict):
                continue
            if number and street:
                if normalize(str(p.get("name", ""))) != normalize(f"{number} {street}"):
                    continue
            elif p.get("match_type") != "exact":
                continue
            if borough and p.get("borough") != borough:
                continue
            matches.append((str(p.get("postalcode") or "") == postcode, _place(feature)))
        # A postcode narrows the choice but is often mistyped, so it never rules out everything.
        exact = [place for same, place in matches if same]
        found = _distinct(exact or [place for _, place in matches])
        spots = {(round(p.lat, 5), round(p.lon, 5)) for p in found}
        if not found:
            raise GeocodeError("address_not_found")
        if len(spots) > 1:
            raise GeocodeError("several_matches", found[:8])
        return found[0]
