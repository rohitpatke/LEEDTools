# NYC Transit Points Estimator

Estimates LEED BD+C: New Construction transit points for a New York City address.
**Estimate only. Not affiliated with, or endorsed by, USGBC or the MTA.** Check every threshold
against the official USGBC rating system.

**Status: phase 4 of 5.** The data pipeline, scoring API, web page and PDF report work. The
deployment guide comes in the next phase.

## Try it

Needs [uv](https://docs.astral.sh/uv/), and Node.js 22 or later for the web page.
The PDF report also needs [Pango](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html),
for example `apt install libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0`.

```sh
uv sync
uv run transit-points update       # download, check and preprocess all data and the map
uv run transit-points status       # what is loaded, and which week is used
uv run transit-points count --version v5 --near 40.7527,-73.9772
uv run transit-points count --version v4 --stop mta_subway:631 --times
uv run pytest
```

`count --near` is a quick check that uses straight-line distance, so it can overcount. The API
measures real walks.

## Run the web page

```sh
(cd web && npm ci && npm run build)
uv run uvicorn --factory transit_points.api:create_app --workers 1 --no-access-log
```

Then open http://127.0.0.1:8000. Keep it to one worker: results and rate limits are held in memory. Results expire after an hour.

| Endpoint | Does |
| --- | --- |
| `GET /api/health` | Says whether the server is up and has data |
| `GET /api/config` | LEED versions and the map address |
| `POST /api/report` | The PDF for a result, given only its id |
| `GET /tiles/nyc.pmtiles` | The background map, read in small ranges |
| `POST /api/suggest` | Address suggestions |
| `POST /api/calculate` | Streams progress steps, then the result, one JSON object per line |

Addresses go in the request body, never in the URL.

While working on the page, run `npm run dev` in `web/` next to the server.

### Browser tests

```sh
cd web && npx playwright install chromium && npm run build && npm run e2e
```

They run on a desktop and a phone screen against a made-up city, so they need no downloads. They
cover the full flow, keyboard use, every error message and automated accessibility checks.

## The PDF report

The report is made from the server's stored result, never from anything the page sends. It is drawn
in a separate process with limits on time and memory, and that process refuses to load any file or
web address. Transport icons on the page and in the report come from one file,
`src/transit_points/config/modes.json`.

## How walks are measured

Walks follow OpenStreetMap streets and paths from the site to each stop, or to the nearest
entrance of a subway station. They start at the city's map point for the address, or at the pin if
it was moved to the real entrance. `scripts/cross_check_walk.py` compares random walks with OSMnx.

## How trips are counted

1. Each feed is reduced to one representative week: seven full days with no holiday, clock change
   or unusual service. Feeds cover different dates, so each has its own week, shown on the result.
2. A departure belongs to the calendar day it happens on. A 25:10 trip on Friday's schedule is a
   Saturday 1:10 AM departure.
3. For each route, the best stop in range is found for each direction, then one direction is used.
4. Trips are added up by day. The weekday with the fewest and the weekend day with the most count.
5. Both the weekday and weekend minimums must be met for a tier.

## What you can change

| File in `src/transit_points/config/` | Holds |
| --- | --- |
| `leed_rules.yaml` | Distances, tiers and points for v4, v4.1 and v5 |
| `settings.yaml` | Choices LEED or the data leave open, each with a conservative default |
| `feeds.yaml` | Feed addresses, allowed hosts, size limits, agencies not loaded |
| `places.yaml` | Street, background map, subway entrance and address search sources, and walking limits |

## Updating feeds

Run `transit-points update` on a schedule, for example daily. Each feed is downloaded, checked and
built separately, then swapped in. If anything fails, the last good copy stays live and every
result says so. The command exits with 1 if any feed failed.

`scripts/cross_check.py` recounts random stops straight from a raw feed with separate code, as a
check on the pipeline.

## Data

Schedules come from the MTA, NYC Ferry and NYC DOT. Feeds belong to their publishers and are not
part of this repository.

The walking network is © OpenStreetMap contributors, available under the
[Open Database License](https://www.openstreetmap.org/copyright), from the BBBike extract of New
York. The background map comes from the same source, in the Shortbread tile format, and is served
from this server. No map service is contacted. Subway entrances come from data.ny.gov and address search from NYC GeoSearch.

## License

Apache-2.0. See [LICENSE](LICENSE).
