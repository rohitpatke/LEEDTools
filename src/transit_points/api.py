"""The web API. Addresses travel only in request bodies, never in URLs or logs."""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .config import load_places
from .errors import describe
from .geocode import GeocodeError
from .report import Renderer, ReportError
from .service import CalculationError, Calculator
from .turns import Busy

MAX_BODY_BYTES = 4096
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=()",
    "Referrer-Policy": "no-referrer",
    # Only this host. Whoever runs the site may have other subdomains without HTTPS.
    "Strict-Transport-Security": "max-age=31536000",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
}
# The page loads everything from this server. MapLibre needs data: and blob: for images only.
PAGE_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
    "connect-src 'self'; worker-src 'self'; manifest-src 'self'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)
MAP_PATH = "/tiles/nyc.pmtiles"
WEB_DIR = Path(__file__).resolve().parents[2] / "web" / "dist"
log = logging.getLogger("transit_points")


def log_failure(what: str, error: Exception) -> None:
    """The type and place only: messages and values can contain the address."""
    trace = error.__traceback__
    while trace and trace.tb_next:
        trace = trace.tb_next
    place = f"{Path(trace.tb_frame.f_code.co_filename).name}:{trace.tb_lineno}" if trace else "?"
    log.error("%s failed: %s at %s", what, type(error).__name__, place)


def headers_for(path: str, ok: bool) -> dict[str, str]:
    if not ok or path.startswith("/api/"):
        return HEADERS
    if path == MAP_PATH:  # the map library compares ETags, so a new map is noticed
        return HEADERS | {"Cache-Control": "public, max-age=3600"}
    # Built files have a hash in their name. The page itself must always be checked.
    cache = "public, max-age=31536000, immutable" if path.startswith("/assets/") else "no-cache"
    return HEADERS | {"Cache-Control": cache, "Content-Security-Policy": PAGE_POLICY}


Address = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=3, max_length=150, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SuggestBody(Body):
    text: Address


MAX_ENTRANCES = load_places().measuring.max_entrances


class Pin(Body):
    # A box around the city. The exact city limits are checked later.
    lat: float = Field(ge=40.47, le=40.93, allow_inf_nan=False)
    lon: float = Field(ge=-74.27, le=-73.69, allow_inf_nan=False)


class CalculateBody(Body):
    version: Literal["v4", "v4.1", "v5"]
    address: Address | None = None
    place_id: str | None = Field(None, pattern=r"^nycpad:[a-z]{1,20}:[0-9]{1,12}$")
    pin: Pin | None = None
    # The building's other entrances. The first is the pin, or the address.
    more_entrances: list[Pin] = Field([], max_length=MAX_ENTRANCES - 1)
    entrance_confirmed: bool = False
    # The person compared nearby transit with local transit maps and found nothing missing.
    coverage_checked: bool = False

    @model_validator(mode="after")
    def one_place(self) -> CalculateBody:
        if (self.address is None) == (self.place_id is None):
            raise ValueError("send either address or place_id")
        return self


class ReportBody(Body):
    # Only the id. Scores or text sent by the page would never be used.
    result_id: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class RateLimiter:
    """Allows `limit` requests a minute per client, refilled steadily."""

    def __init__(
        self, limit: int, clock: Callable[[], float] = time.monotonic, max_clients: int = 20_000
    ):
        self.limit, self.clock, self.max_clients = limit, clock, max_clients
        self._clients: OrderedDict[str, tuple[float, float]] = OrderedDict()
        self._lock = threading.Lock()

    def allow(self, client: str) -> bool:
        now = self.clock()
        with self._lock:
            tokens, then = self._clients.pop(client, (float(self.limit), now))
            tokens = min(self.limit, tokens + (now - then) * self.limit / 60)
            allowed = tokens >= 1
            self._clients[client] = (tokens - allowed, now)
            while len(self._clients) > self.max_clients:
                self._clients.popitem(last=False)
        return allowed


def client_key(host: str | None) -> str:
    """One IPv4 address, or one IPv6 /64, which is what a single customer usually gets."""
    try:
        address = ipaddress.ip_address(host or "")
    except ValueError:
        return "unknown"
    if address.version == 6:
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network((address, 64), strict=False))
    return str(address)


class LimitBody:
    """Refuses large request bodies, whatever Content-Length claims."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        body, more = b"", True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return None
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > MAX_BODY_BYTES:
                response = JSONResponse({"error": describe("invalid_request")}, 413, HEADERS)
                return await response(scope, receive, send)
        sent = False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        return await self.app(scope, replay, send)


class Limited(Exception):
    pass


def _limit(name: str) -> Callable:
    def check(request: Request) -> None:
        host = request.client.host if request.client else None
        if not request.app.state.limiters[name].allow(client_key(host)):
            raise Limited

    return check


def create_app(
    calculator: Calculator | None = None,
    limits: dict[str, int] | None = None,
    web_dir: Path | None = None,
    renderer: Renderer | None = None,
) -> FastAPI:
    # httpx logs full URLs, and the address search has the address in its URL.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    app = FastAPI(
        title="NYC Transit Points Estimator", docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.calculator = calculator or Calculator(Path(os.environ.get("DATA_DIR", "data")))
    app.state.renderer = renderer or Renderer()
    per_minute = {"suggest": 90, "calculate": 12, "report": 6} | (limits or {})
    app.state.limiters = {name: RateLimiter(n) for name, n in per_minute.items()}

    @app.middleware("http")
    async def add_headers(request: Request, call_next):
        try:
            response = await call_next(request)
        except Exception as error:  # noqa: BLE001
            log_failure("request", error)
            response = JSONResponse({"error": describe("unexpected")}, 500)
        response.headers.update(headers_for(request.url.path, response.status_code < 400))
        return response

    app.add_middleware(LimitBody)  # added last, so it runs first

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError):
        # Which fields were wrong, never what was sent.
        fields = sorted({str(e["loc"][-1]) for e in error.errors()})
        return JSONResponse({"error": describe("invalid_request", fields=fields)}, 422)

    @app.exception_handler(Limited)
    async def limited(request: Request, error: Limited):
        return JSONResponse({"error": describe("rate_limited")}, 429, {"Retry-After": "60"})

    @app.get("/api/health")
    def health() -> JSONResponse:
        try:
            app.state.calculator.data()
        except CalculationError as error:
            return JSONResponse({"ok": False, "error": error.detail}, 503)
        return JSONResponse({"ok": True})

    @app.get("/api/config")
    def config() -> JSONResponse:
        calc = app.state.calculator
        return JSONResponse(
            {
                "versions": [
                    {
                        "id": id_,
                        "label": v.label,
                        "credit": v.credit,
                        "max_points": max(t.points for t in v.tiers),
                        "credit_max_points": v.credit_max_points,
                    }
                    for id_, v in calc.rules.versions.items()
                ],
                "max_entrances": MAX_ENTRANCES,
                "map": MAP_PATH if calc.place_store.map_file() else None,
            }
        )

    @app.get(MAP_PATH)
    def background_map() -> Response:
        path = app.state.calculator.place_store.map_file()
        if path is None:
            return JSONResponse({"error": describe("data_unavailable")}, 404)
        return FileResponse(path, media_type="application/octet-stream")

    @app.post("/api/suggest", dependencies=[Depends(_limit("suggest"))])
    def suggest(body: SuggestBody) -> JSONResponse:
        try:
            found = app.state.calculator.geocoder.suggest(body.text)
        except GeocodeError as error:
            return JSONResponse({"error": describe(error.code)}, 503)
        return JSONResponse(
            {
                "suggestions": [
                    {"place_id": p.place_id, "label": p.label, "lat": p.lat, "lon": p.lon}
                    for p in found
                ]
            }
        )

    @app.post("/api/calculate", dependencies=[Depends(_limit("calculate"))])
    def calculate(body: CalculateBody) -> StreamingResponse:
        """Newline-delimited JSON: a line per step, then one line with the result or an error."""
        pin = (body.pin.lat, body.pin.lon) if body.pin else None

        def lines() -> Iterator[str]:
            try:
                for item in app.state.calculator.run(
                    body.version,
                    body.address,
                    body.place_id,
                    pin,
                    body.entrance_confirmed,
                    [(p.lat, p.lon) for p in body.more_entrances],
                    body.coverage_checked,
                ):
                    yield json.dumps(item) + "\n"
            except CalculationError as error:
                yield json.dumps({"error": error.detail}) + "\n"
            except Exception as error:  # noqa: BLE001
                log_failure("calculation", error)
                yield json.dumps({"error": describe("unexpected")}) + "\n"

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    @app.post("/api/report", dependencies=[Depends(_limit("report"))])
    def report(body: ReportBody) -> Response:
        """The PDF, made from the stored result. The id is in the body to keep it out of logs."""
        calc = app.state.calculator
        result = calc.results.get(body.result_id)
        if result is None:
            return JSONResponse({"error": describe("result_expired")}, 404)
        try:
            pdf = app.state.renderer.render(result, calc.place_store.map_file())
        except Busy:
            return JSONResponse({"error": describe("report_busy")}, 503, {"Retry-After": "60"})
        except ReportError as error:
            log.error("report failed: %s", error)
            return JSONResponse({"error": describe("report_failed")}, 500)
        name = f"leed-{result['version']}-transit-estimate.pdf"
        disposition = {"Content-Disposition": f'attachment; filename="{name}"'}
        return Response(pdf, media_type="application/pdf", headers=disposition)

    web_dir = web_dir or Path(os.environ.get("WEB_DIR", WEB_DIR))
    if web_dir.is_dir():
        app.mount("/", StaticFiles(directory=web_dir, html=True))
    return app
