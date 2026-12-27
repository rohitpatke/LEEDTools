"""Unpacks an untrusted GTFS zip: known file names only, size capped."""

from __future__ import annotations

import zipfile
import zlib
from pathlib import Path

WANTED = (
    "agency.txt",
    "calendar.txt",
    "calendar_dates.txt",
    "feed_info.txt",
    "frequencies.txt",
    "routes.txt",
    "stop_times.txt",
    "stops.txt",
    "trips.txt",
)
CHUNK = 1 << 20
MAX_MEMBERS = 200


class UnsafeZip(Exception):
    pass


def extract(source: Path, target: Path, max_file_bytes: int, max_total_bytes: int) -> set[str]:
    """Extract the known GTFS files into target and return their names.

    The files may sit at the top level or together inside one folder, as NYC DOT ships them.
    Sizes are counted while unpacking, because the sizes a zip declares can lie.
    """
    found: set[str] = set()
    total = 0
    try:
        with zipfile.ZipFile(source) as archive:
            members = archive.infolist()
            if len(members) > MAX_MEMBERS:
                raise UnsafeZip("too many files in the zip")
            tops = {m.filename.split("/")[0] for m in members}
            wrapped = len(tops) == 1 and all("/" in m.filename for m in members)
            folder = f"{tops.pop()}/" if wrapped else ""
            for member in members:
                name = member.filename
                if name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/"):
                    raise UnsafeZip(f"unsafe path in the zip: {name!r}")
                name = name.removeprefix(folder)
                if name not in WANTED:
                    continue
                if name in found:
                    raise UnsafeZip(f"{name} appears twice in the zip")
                found.add(name)
                size = 0
                with archive.open(member) as src, (target / name).open("xb") as out:
                    while chunk := src.read(CHUNK):
                        size += len(chunk)
                        total += len(chunk)
                        if size > max_file_bytes or total > max_total_bytes:
                            raise UnsafeZip("unzipped size is over the limit")
                        out.write(chunk)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError) as error:
        raise UnsafeZip(f"not a readable zip: {error}") from error
    return found
