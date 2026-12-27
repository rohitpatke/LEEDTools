"""Distances on the ground."""

from __future__ import annotations

import numpy as np

EARTH_M = 6_371_008.8
MILE_M = 1609.344
# A flat map centred on New York City, used only to search for what is nearby. Every distance
# that is reported comes from haversine_m.
LAT0, LON0 = 40.7, -73.95
M_PER_DEG = EARTH_M * np.pi / 180


def haversine_m(lat1, lon1, lat2, lon2):
    a, b = np.radians(lat1), np.radians(lat2)
    h = (
        np.sin((b - a) / 2) ** 2
        + np.cos(a) * np.cos(b) * np.sin(np.radians(np.subtract(lon2, lon1)) / 2) ** 2
    )
    return 2 * EARTH_M * np.arcsin(np.sqrt(h))


def to_xy(lat, lon):
    x = (np.asarray(lon) - LON0) * M_PER_DEG * np.cos(np.radians(LAT0))
    y = (np.asarray(lat) - LAT0) * M_PER_DEG
    return np.column_stack([np.atleast_1d(x), np.atleast_1d(y)])


def to_lonlat(xy):
    lon = xy[:, 0] / (M_PER_DEG * np.cos(np.radians(LAT0))) + LON0
    return np.column_stack([lon, xy[:, 1] / M_PER_DEG + LAT0])
