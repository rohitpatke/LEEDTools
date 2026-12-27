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

## Put it online

```sh
git clone https://github.com/rohitpatke/LEEDTools.git
cd LEEDTools
cp .env.example .env
```

Set these in `.env`, with your own domain:

```sh
SITE_ADDRESS=transit.example.org
BIND=0.0.0.0
HTTP_PORT=80
HTTPS_PORT=443
```

Then start it:

```sh
docker compose up --build --detach
docker compose logs --follow updater    # Ctrl+C stops watching, not the updater
```

The page opens right away. It can calculate once the first download is finished, usually within a
few minutes. The certificate is fetched and renewed by itself.

## Check it

```sh
curl https://transit.example.org/api/health          # {"ok":true}
curl -I http://transit.example.org                   # redirects to https://
curl -I https://transit.example.org                  # shows strict-transport-security
docker compose exec updater transit-points status    # what is loaded, and its dates
```

Then calculate an address you know, and download its PDF.

## Look after it

- **Data terms:** this app is for noncommercial use only. [Data terms](data-terms.md) says what each
  agency allows, and how to turn a feed off.
- **New schedules** arrive by themselves. If a download fails or looks wrong, the last good copy
  stays in use, every result says so, and the updater tries again after an hour.
- **Update one source now:** `docker compose exec updater transit-points update --only mta_subway`
- **Install a new version:** `git pull && docker compose up --build --detach`. Results people have
  open expire, and they need to press Calculate again. Do this at least monthly, because it also
  brings security fixes for the system packages. Add `--pull` and `--no-cache` to
  `docker compose build` to force them.
- **Go back:** `git checkout v1.0.0 && docker compose up --build --detach`
- **Watch it:** point an uptime monitor at `/api/health`. It answers 503 when there is no data.
- **Backups** aren't needed. All data can be downloaded again. Keep a copy of `.env`.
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
| "Transit data isn't available right now" | Wait for the first download. Then read `docker compose logs updater` |
| A certificate warning | Check that the domain points to this server and ports 80 and 443 are open, then read `docker compose logs proxy` |
| "The latest update failed" in results | Read `docker compose logs updater`. The source may be down for a while or have moved |
| "Port is already allocated" | Another program uses it. Stop that program, or change `HTTP_PORT` |
