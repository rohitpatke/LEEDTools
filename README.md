# NYC Transit Points Estimator

Estimates LEED BD+C: New Construction transit points for a New York City address.
**Estimate only. Not affiliated with, or endorsed by, USGBC or the MTA.** Check every threshold
against the official USGBC rating system.

It gives version-specific, evidence-supported preliminary transit credit estimates for LEED v4, v4.1
and v5, subject to source completeness and project-specific verification. It is not a LEED-validated
calculation.

**For education and demonstration only. Commercial use is not allowed,** under the project's
[license](#license). Each agency's own terms also apply to its schedules.

Give it an address and a LEED version (v4, v4.1 or v5). It measures the walk to every nearby stop,
counts weekday and weekend trips from the published schedules, and shows the points on a page with
a map, a route table and a PDF report.

## Run it

Needs [Docker](https://docs.docker.com/get-started/get-docker/) with Compose 2.24 or later.

```sh
git clone https://github.com/rohitpatke/LEEDTools.git && cd LEEDTools
docker compose up --build
```

Open http://localhost:8080. The first download of schedules and streets takes a few minutes, and
until then the page says that data isn't available. After that, it updates itself.

To put it on the internet with HTTPS, follow the [deployment guide](docs/deployment.md).

## Work on the code

Needs [uv](https://docs.astral.sh/uv/), Node.js 22 or later, and
[Pango](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html) for the PDF, for example
`apt install libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0`.

```sh
uv sync
uv run transit-points update       # download, check and preprocess all data and the map
uv run transit-points status       # what is loaded, and which week is used
uv run pytest
(cd web && npm ci && npm run build)
uv run uvicorn --factory transit_points.api:create_app --workers 1 --no-access-log
```

Then open http://127.0.0.1:8000. Keep it to one worker: results and rate limits
are held in memory. Results expire after an hour.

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

### Count from the command line

```sh
uv run transit-points count --version v5 --near 40.7527,-73.9772
uv run transit-points count --version v4 --stop mta_subway:631 --times
```

`--near` is a quick check that uses straight-line distance, so it can overcount. The page and the
API measure real walks.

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
it was moved to the real entrance. A building can have up to five functional entrances. Each stop is
then measured from the closest one, and each route still counts once. `scripts/cross_check_walk.py` compares random walks with OSMnx.

## How trips are counted

1. Each feed is reduced to one representative week: seven full days with no holiday, clock change
   or unusual service. Feeds cover different dates, so each has its own week, shown on the result.
2. A departure belongs to the calendar day it happens on. A 25:10 trip on Friday's schedule is a
   Saturday 1:10 AM departure.
3. For each route, the best stop in range is found for each direction, then one direction is used.
4. A trip counts where riders can get on or off. Two buses that leave at the same minute are two
   trips. A trip is dropped only if the feed lists one vehicle twice. Every result also shows the
   total for boarding only.
5. Trips are added up by day. The weekday with the fewest counts. The weekend figure is the average
   of Saturday and Sunday for v4, and the day with the most for v4.1 and v5. A v4 weekend day with no
   trips is averaged in as zero. The result then also shows what a stricter reading gives, and says to get
   GBCI's answer in writing if the points differ.
6. Both the weekday and weekend minimums must be met for a tier. Under v4, one more point is added
   if two or more routes serve the site and none supplies over 60% of its own trips.
7. LEED leaves the stop and direction for each route to the project team. The defaults claim less
   service, but under v4 that can raise the score, because it can earn the extra point. So the app
   also scores the other eligible choices and shows the lowest and highest results it found.

Whether Select Bus Service, the Roosevelt Island Tram and the Staten Island Railway fit a LEED type
is a judgment. [Transit classifications](docs/transit-classifications.md) explains each one, and a
result says when its trips or score depend on it.

## When a result is incomplete

NJ Transit, Westchester Bee-Line and some private buses and ferries are not loaded. A result near a
place they serve is marked incomplete, on the page and on every page of the PDF. The places are in
`feeds.yaml`. Every result has one of three states:

| State | Means |
| --- | --- |
| `known_missing_service` | A service that is not loaded may run near the site. The result is incomplete |
| `coverage_not_verified` | Nothing is known to be missing, but nobody has checked |
| `verified_complete` | A person confirmed that they compared nearby transit with local transit maps. The app cannot check that itself |

A result also says whether someone confirmed the pin as a functional entrance, and
which walks to check on site.

- **NJ Transit** gives its schedules only to [registered developers](https://developer.njtransit.com/).
- **Bee-Line** asks users of its schedules to accept
  [the county's terms](https://planning.westchestercountyny.gov/transportation-planning/gfts-developers-transit-api/transit-api-service-terms-of-service).

A public file is not permission to use it. [Data terms](docs/data-terms.md) lists what each source
allows, and how to record an acceptance or turn a feed off. A feed whose terms have not been reviewed, or
that needs an acceptance nobody has recorded, is neither downloaded nor used.

## What you can change

| File in `src/transit_points/config/` | Holds |
| --- | --- |
| `leed_rules.yaml` | Distances, tiers and points for v4, v4.1 and v5 |
| `settings.yaml` | Choices LEED or the data leave open, each listed on every result |
| `classifications.yaml` | Services whose LEED type is a judgment, and the other reading of each |
| `feeds.yaml` | Feed addresses and terms, allowed hosts, size limits, agencies not loaded |
| `places.yaml` | Street, background map, subway entrance and address search sources, and walking limits |

## Updating feeds

With Docker, the `updater` service does this. Otherwise keep `transit-points schedule` running. It
updates schedules daily, and streets, the map and subway entrances weekly. `transit-points update`
updates everything once, and exits with 1 if anything failed.

Each source is downloaded, checked and built separately, then swapped in. If anything fails, the
last good copy stays live and every result says so.

`scripts/cross_check.py` recounts random stops straight from a raw feed with separate code, as a
check on the pipeline.

Every result lists the address, download date and SHA-256 code of each file it used. Old files are not
kept, so save the agency timetables for a submission when you make the report.

`tests/golden/` holds a small fixed schedule with answers worked out by hand, so that the score and the
PDF cannot drift away from the LEED tables together.

## Data and attribution

No transit or map data is part of this repository. Each copy of the app downloads its own.

| Data | From | Terms |
| --- | --- | --- |
| Subway, bus and rail schedules | [MTA](https://www.mta.info/developers), stored on your own server | [MTA terms](https://www.mta.info/developers/terms-and-conditions) |
| NYC Ferry schedules | [NYC Ferry](https://ferry.nyc/developer-tools) | Developer terms on that page |
| PATH schedules | [Port Authority of New York and New Jersey](https://www.panynj.gov/path/) | None found, permission not confirmed |
| Nassau bus schedules | [NICE](https://www.nicebus.com/Passenger-Information/App-showcase) | [NICE developer agreement](https://www.nicebus.com/NiceBus/media/NiceBus-Images/131030_Legal-Agreements.pdf), accepted by downloading |
| NY Waterway ferry schedules | [NY Waterway](https://www.nywaterway.com/) | None found, permission not confirmed |
| Roosevelt Island tram and bus schedules | Roosevelt Island Operating Corporation, through [Trillium](https://trilliumtransit.com/) | None found, permission not confirmed |
| Staten Island Ferry schedules | NYC DOT | [NYC Open Data terms](https://www.nyc.gov/html/data/terms.html) |
| Subway entrances | MTA, on [data.ny.gov](https://data.ny.gov/d/i9wp-a4ja) | data.ny.gov terms of use |
| Address search | [NYC GeoSearch](https://geosearch.planninglabs.nyc), NYC Department of City Planning | |
| Streets, paths and background map | © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), prepared by [BBBike](https://download.bbbike.org/osm/) | [Open Database License](https://opendatacommons.org/licenses/odbl/) |

Schedules can be incomplete or out of date, and this project makes no promise that they are
accurate. The page and the PDF credit OpenStreetMap, as its license requires. If you change
either, keep that credit.

The icons are drawn for this project. It uses no MTA or LEED logos and no MTA maps. LEED is a
trademark of the U.S. Green Building Council.

## Help and security

[CONTRIBUTING.md](CONTRIBUTING.md) says how to make a change. [SECURITY.md](SECURITY.md) says how
to report a vulnerability, and [docs/security-review.md](docs/security-review.md) what was checked.

## License

[PolyForm Noncommercial License 1.0.0](LICENSE). You may use, change and share the code for any
noncommercial purpose. It is source-available, not open source, because it does not allow commercial use.
Earlier versions had a different license. See [License history](docs/license-history.md).
