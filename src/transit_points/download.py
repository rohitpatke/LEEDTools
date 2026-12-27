"""Downloads feeds from an allowlist of hosts, with time and size limits."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from .config import Limits

USER_AGENT = "transit-points-nyc"
MAX_REDIRECTS = 3
CONNECT_PAUSES_S = (5, 20, 60)  # waits before trying again when a server does not answer


class DownloadError(Exception):
    pass


@dataclass(frozen=True)
class Download:
    sha256: str
    last_modified: str | None


def check_url(url: str, allowed: Mapping[str, Sequence[str]]) -> None:
    parts = urlsplit(url)
    default_port = {"http": 80, "https": 443}.get(parts.scheme)
    if parts.scheme not in allowed.get(parts.hostname or "", ()):
        raise DownloadError(f"not on the allowlist: {parts.scheme}://{parts.hostname}")
    if parts.username or parts.password or parts.port not in (None, default_port):
        raise DownloadError("credentials and custom ports are not allowed in feed URLs")


def download(
    url: str,
    target: Path,
    allowed: Mapping[str, Sequence[str]],
    limits: Limits,
    transport: httpx.BaseTransport | None = None,
) -> Download:
    """Stream url to target, trying again when the server cannot be reached."""
    for pause in CONNECT_PAUSES_S:
        try:
            return _download(url, target, allowed, limits, transport)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            time.sleep(pause)
    try:
        return _download(url, target, allowed, limits, transport)
    except (httpx.ConnectError, httpx.ConnectTimeout) as error:
        raise DownloadError(f"{type(error).__name__}: {error}") from error


def _download(
    url: str,
    target: Path,
    allowed: Mapping[str, Sequence[str]],
    limits: Limits,
    transport: httpx.BaseTransport | None,
) -> Download:
    """Every redirect is checked against the allowlist again."""
    cap = limits.max_download_mb * 1_000_000
    deadline = time.monotonic() + limits.total_timeout_s
    timeout = httpx.Timeout(limits.read_timeout_s, connect=limits.connect_timeout_s)
    try:
        with httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
            transport=transport,
        ) as client:
            for _ in range(MAX_REDIRECTS + 1):
                check_url(url, allowed)
                with client.stream("GET", url) as response:
                    if response.is_redirect:
                        url = urljoin(url, response.headers["location"])
                        continue
                    if response.status_code != 200:
                        raise DownloadError(f"HTTP {response.status_code}")
                    digest, size = hashlib.sha256(), 0
                    with target.open("wb") as out:
                        for chunk in response.iter_bytes():
                            size += len(chunk)
                            if size > cap:
                                raise DownloadError(f"larger than {limits.max_download_mb} MB")
                            if time.monotonic() > deadline:
                                raise DownloadError("took too long")
                            digest.update(chunk)
                            out.write(chunk)
                    return Download(digest.hexdigest(), response.headers.get("last-modified"))
            raise DownloadError("too many redirects")
    except (httpx.ConnectError, httpx.ConnectTimeout):
        raise
    except httpx.HTTPError as error:
        raise DownloadError(f"{type(error).__name__}: {error}") from error
