# The base images are pinned by digest. Dependabot proposes updates.
FROM node:26-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e AS web
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY src/transit_points/config/modes.json /build/src/transit_points/config/modes.json
COPY web/ ./
RUN npm run build

FROM ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd AS python
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates python3 python3-venv
RUN python3 -m venv /opt/uv && /opt/uv/bin/pip install --no-cache-dir uv==0.11.32
WORKDIR /build
ENV UV_PROJECT_ENVIRONMENT=/app/venv UV_PYTHON=/usr/bin/python3 UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 UV_NO_CACHE=1
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN /opt/uv/bin/uv sync --locked --no-dev --no-install-project
COPY src/ src/
RUN /opt/uv/bin/uv sync --locked --no-dev --no-editable

FROM ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd
# Pango draws the text of the PDF report. Inter and DejaVu are its fonts.
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends ca-certificates fontconfig fonts-dejavu-core \
        fonts-inter libharfbuzz-subset0 libpango-1.0-0 libpangoft2-1.0-0 python3 tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin app \
    && install -d -o app -g app /data
COPY --from=python /app/venv /app/venv
COPY --from=web /build/web/dist /app/web
COPY LICENSE /app/LICENSE
ENV PATH=/app/venv/bin:/usr/bin:/bin HOME=/tmp LANG=C.UTF-8 PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/data WEB_DIR=/app/web
USER 10001
VOLUME /data
EXPOSE 8000
# One worker: results and rate limits are held in memory. No access log: it would hold visitors'
# network addresses. compose.yaml publishes only the proxy, so its forwarded address is trusted.
CMD ["uvicorn", "--factory", "transit_points.api:create_app", "--host", "0.0.0.0", "--port", "8000", \
    "--workers", "1", "--no-access-log", "--no-server-header", "--proxy-headers", \
    "--forwarded-allow-ips", "*", "--limit-concurrency", "200", "--timeout-graceful-shutdown", "20"]
