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
| PATH | None found. See below | Not stated | On, marked "permission not confirmed" |
| NY Waterway | None found for the file. See below | Not stated | On, marked "permission not confirmed" |
| Roosevelt Island tram and buses | None found. See below | Not stated | On, marked "permission not confirmed" |
| NJ Transit | [Agreement](https://developer.njtransit.com/terms/). Needs a registered account | Not to be relied on for commercial purposes | Not included |
| Westchester Bee-Line | [County terms](https://planning.westchestercountyny.gov/transportation-planning/gfts-developers-transit-api/transit-api-service-terms-of-service). Only to promote the Bee-Line and help the public use it | Not stated | Not included |

## Feeds without published terms

A public download is not a license. For these three, nobody has confirmed that the schedules may be reused,
so every result and PDF that uses them says "permission not confirmed".

| Source | What was looked at | Who to ask |
| --- | --- | --- |
| PATH | Its [download page](https://www.panynj.gov/path/download-schedules.html) has no terms. The Port Authority's sites say "All rights reserved" | The Port Authority, through [its website](https://www.panynj.gov/) |
| NY Waterway | The file has no terms. The [website terms](https://www.nywaterway.com/TermsAndConditions.aspx) say website content may not be used without permission. They do not mention schedule data | [NY Waterway](https://www.nywaterway.com/Contact.aspx) |
| Roosevelt Island | The Roosevelt Island Operating Corporation and [Trillium](https://trilliumtransit.com/gtfs-maintenance-terms-of-service), which hosts the file, publish no license for reuse | info@rioc.ny.gov |

**Before you put the app on a public website,** ask each one. This text can be used:

> I run a noncommercial website, for education and demonstration, that estimates how much public transit
> serves an address in New York City. May it download your published GTFS schedule file each day, store it on
> its own server, and show stop names, route names and departure times from it, with credit to you? Are there
> terms or a credit line you would like me to use?

- **If they agree,** record it in `deployment/terms.yaml` as shown below, and the mark goes away. Keep their
  answer.
- **If they refuse, or you prefer to wait,** add the feed to `turned_off`. Results near its stops are then
  marked as missing a known service.

## Bee-Line

**Bee-Line needs a question first.** Its terms limit use to promoting the Bee-Line and helping people ride
it. A LEED estimate may not fit that, so ask the county before accepting. Files listed on other sites come
with the same terms.

## How the app enforces this

- Every feed must have a `terms` entry, or the app does not start.
- A feed with no `reviewed` date is not downloaded.
- A feed with `acceptance: operator` is not downloaded until the acceptance is recorded.
- A recorded acceptance or permission stops counting after its `expires_on` day, or when the `version` in
  `feeds.yaml` changes. The feed is then off, even while the app is running.
- A feed that is off is also not used if an old copy is on the disk. Results near its stops are then
  marked as missing a known service.

## Recording your choices

Copy `deployment/terms.example.yaml` to `deployment/terms.yaml` and edit it. Git ignores that file, so
names stay private. Never put a password or key in it. Then restart the app. With Docker:
`docker compose up --detach --force-recreate`.

`tests/test_terms_enforcement.py` checks each of these through the running app, with a copy of the feed
already on disk.

If the file is not valid, the app stops rather than guess.
