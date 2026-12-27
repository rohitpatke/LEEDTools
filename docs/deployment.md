# Deployment guide

One server runs everything with Docker Compose:

| Service | Does | Reachable from outside |
| --- | --- | --- |
| `proxy` | HTTPS, certificates, slow and oversized requests ([Caddy](https://caddyserver.com/docs/)) | Yes |
| `app` | The page, the scoring API and the PDF reports | No |
| `updater` | Downloads and checks schedules daily, streets, map and subway entrances weekly | No |

## What you need

- A Linux server with 2 processors, 4 GB of memory and 10 GB of free disk. Updates peak at about
  1.1 GB of memory, and each report uses about 0.4 GB.
- [Docker Engine](https://docs.docker.com/engine/install/) with Compose 2.24 or later.
- A domain name whose DNS record points to the server.
- Ports 80 and 443 open to the internet. Both are needed to get a certificate.

## Before you start

- **It needs a server that stays on,** such as a virtual server (VPS). Hosts for static pages, such as GitHub
  Pages or Netlify, can't run it. Hosts that put idle apps to sleep don't suit it either.
- **Decide about three schedule sources.** PATH, NY Waterway and Roosevelt Island publish no terms for reuse.
  [Data terms](data-terms.md#feeds-without-published-terms) has a request you can send them, and shows how to
  turn a source off. Settle this before the site is public.
- **Keep it noncommercial.** The code's [license](../LICENSE) and the bus agreement for NICE both require it.

## Put it online

```sh
git clone https://github.com/rohitpatke/LEEDTools.git
cd LEEDTools
scripts/deploy.sh transit.example.org    # your own domain
```

The script checks the server and the domain, writes `.env`, builds and starts everything, and waits for the
first download, which takes 2 to 15 minutes. It then checks the site from the outside: the page, HTTPS, the
map, one real calculation and its PDF. The certificate is fetched and renewed by itself.

To do the same by hand, copy `.env.example` to `.env`, set its four values, and run
`docker compose up --build --detach`.

GitHub runs this script every week, and after every change to the code, on a clean machine with the real
schedules. See `.github/workflows/deploy-test.yml`.

## Check it

```sh
scripts/check-site.sh https://transit.example.org    # works from any computer
docker compose exec updater transit-points status    # what is loaded, and its dates
docker compose exec updater transit-points terms     # which sources are on, and their terms
```

## Look after it

- **Data terms:** this app is for noncommercial use only. [Data terms](data-terms.md) says what each
  agency allows, and how to turn a feed off.
- **New schedules** arrive by themselves. If a download fails or looks wrong, the last good copy
  stays in use, every result says so, and the updater tries again after an hour. While there is no copy at all,
  as on a new server, it tries again after 10 minutes.
- **Update one source now:** `docker compose exec updater transit-points update --only mta_subway`
- **Install a new version:** `git pull && scripts/deploy.sh`. Results people have
  open expire, and they need to press Calculate again. Do this at least monthly, because it also
  brings security fixes for the system packages. Add `--pull` and `--no-cache` to
  `docker compose build` to force them.
- **Go back:** `git checkout v1.0.0 && docker compose up --build --detach`, with the version you want
- **Watch it:** point an uptime monitor at `/api/health`. It answers 503 when there is no data.
- **Backups** aren't needed. All data can be downloaded again. Keep a copy of `.env` and `deployment/terms.yaml`.
- **Remove everything,** including data and certificates: `docker compose down --volumes`

## Good to know

- **Run one copy.** Results and rate limits are in memory, so don't add workers or replicas.
- **Behind a CDN or another proxy,** every visitor seems to come from that proxy and shares one
  rate limit. Tell Caddy which addresses to trust with
  [`trusted_proxies`](https://caddyserver.com/docs/caddyfile/options#trusted-proxies) in the
  `Caddyfile`. Never trust all addresses.
- **IPv6 visitors** can share one rate limit too, unless IPv6 is
  [enabled for the Docker network](https://docs.docker.com/engine/daemon/ipv6/).
- **Logs** hold no addresses that people type. Access logs are off, because they would hold
  visitors' network addresses.
- **If you limit outgoing traffic,** allow these hosts on port 443: `rrgtfsfeeds.s3.amazonaws.com`,
  `www.nyc.gov`, `nycferry.connexionz.net`, `nywaterway.connexionz.net`, `www.panynj.gov`,
  `www.nicebus.com`, `data.trilliumtransit.com`, `download.bbbike.org`, `data.ny.gov` and
  `geosearch.planninglabs.nyc`, plus Let's Encrypt and ZeroSSL for certificates.
- **Change a LEED rule or setting:** edit the files in `src/transit_points/config/`, then run
  `docker compose up --build --detach`.

## If something is wrong

| You see | Do this |
| --- | --- |
| "Transit data isn't available right now" | Wait for the first download. The site opens once a schedule and the street map are in. Then read `docker compose logs updater` |
| A certificate warning | Check that the domain points to this server and ports 80 and 443 are open, then read `docker compose logs proxy` |
| "The latest update failed" in results | Read `docker compose logs updater`. The source may be down for a while or have moved |
| "Port is already allocated" | Another program uses it. Stop that program, or change `HTTP_PORT` |
