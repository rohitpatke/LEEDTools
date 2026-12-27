"""The background map: one PMTiles file, unpacked from an untrusted zip and checked."""

from __future__ import annotations

import struct
import zipfile
import zlib
from pathlib import Path

from .slot import InvalidData

FORMAT = 1
NAME = "map.pmtiles"
CHUNK = 1 << 20
NEW_YORK = (-74.26, 40.49, -73.70, 40.92)  # west, south, east, north


def build_tiles(source: Path, built: Path, max_bytes: int) -> dict:
    """Copy the only .pmtiles file out of the zip. Its name in the zip is never used."""
    target = built / NAME
    try:
        with zipfile.ZipFile(source) as archive:
            found = [m for m in archive.infolist() if m.filename.endswith(".pmtiles")]
            if len(found) != 1:
                raise InvalidData(f"expected one .pmtiles file, found {len(found)}")
            size = 0
            with archive.open(found[0]) as src, target.open("xb") as out:
                while chunk := src.read(CHUNK):
                    size += len(chunk)
                    if size > max_bytes:
                        raise InvalidData("the unzipped map is over the size limit")
                    out.write(chunk)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError) as error:
        raise InvalidData(f"not a readable zip: {error}") from error
    return check_header(target)


def check_header(path: Path) -> dict:
    """Reads the fixed 127-byte PMTiles v3 header."""
    with path.open("rb") as f:
        head = f.read(127)
    if len(head) < 127 or head[:8] != b"PMTiles\x03":
        raise InvalidData("not a PMTiles version 3 file")
    size = path.stat().st_size
    for start in (8, 24, 40, 56):  # root directory, metadata, leaf directories, tiles
        offset, length = struct.unpack_from("<QQ", head, start)
        if offset + length > size:
            raise InvalidData("the map file is cut short")
    tile_type, min_zoom, max_zoom = head[99], head[100], head[101]
    west, south, east, north = (n / 1e7 for n in struct.unpack_from("<iiii", head, 102))
    if tile_type != 1 or max_zoom < 14:
        raise InvalidData("the map has no street-level vector tiles")
    w, s, e, n = NEW_YORK
    if west > w or south > s or east < e or north < n:
        raise InvalidData("the map does not cover New York City")
    return {"min_zoom": min_zoom, "max_zoom": max_zoom, "bytes": size}
