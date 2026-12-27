# Data terms

What each source of schedules allows, as read on December 27, 2026. This is a plain summary, not legal
advice, and the source's own words decide. The app's copy of this list is in
`src/transit_points/config/feeds.yaml`, and `transit-points terms` prints it with the state of each feed.

This project is for education and demonstration only, so it needs only noncommercial use.

| Source | Terms | Commercial use | How it is handled |
| --- | --- | --- | --- |
| MTA subway, buses, LIRR and Metro-North | [MTA terms](https://www.mta.info/developers/terms-and-conditions). Host the data yourself, and do not say it is accurate, complete or timely | No limit found | On. Downloading accepts them |
| NYC Ferry | [Developer tools](https://ferry.nyc/developer-tools). A revocable right to use the data to support products | Not stated | On. Downloading accepts them |
| Staten Island Ferry | [NYC terms](https://www.nyc.gov/html/data/terms.html) | Not stated | On. Using the data accepts them |
| NICE | [Developer agreement](https://www.nicebus.com/NiceBus/media/NiceBus-Images/131030_Legal-Agreements.pdf). NICE owns the data and can revoke the agreement | Not allowed for its trademarks and copyrighted materials | On, for noncommercial use. Downloading accepts them |
| PATH, NY Waterway, Roosevelt Island | None found where the files are published. That is not the same as permission | Not stated | On |
| NJ Transit | [Agreement](https://developer.njtransit.com/terms/). Needs a registered account | Not to be relied on for commercial purposes | Not included |
| Westchester Bee-Line | [County terms](https://planning.westchestercountyny.gov/transportation-planning/gfts-developers-transit-api/transit-api-service-terms-of-service). Only to promote the Bee-Line and help the public use it | Not stated | Not included |

**Bee-Line needs a question first.** Its terms limit use to promoting the Bee-Line and helping people ride
it. A LEED estimate may not fit that, so ask the county before accepting. Files listed on other sites come
with the same terms.

## How the app enforces this

- Every feed must have a `terms` entry, or the app does not start.
- A feed with no `reviewed` date is not downloaded.
- A feed with `acceptance: operator` is not downloaded until the acceptance is recorded, and is not used
  if its `version` changes later.
- A feed that is off is also not used if an old copy is on the disk. Results near its stops are then
  marked as missing a known service.

## Recording your choices

Copy `deployment/terms.example.yaml` to `deployment/terms.yaml` and edit it. Git ignores that file, so
names stay private. Never put a password or key in it. Then restart the app. With Docker:
`docker compose up --detach --force-recreate`.

If the file is not valid, the app stops rather than guess.
