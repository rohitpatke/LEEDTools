#!/bin/sh
# Puts the site online on this server, or updates it. Run it from a clone of the repository.
#   scripts/deploy.sh transit.example.org
# The first run writes .env. Later runs need no domain.
set -eu
cd "$(dirname "$0")/.."

stop() {
    echo "$1" >&2
    exit 1
}

command -v curl >/dev/null || stop "Install curl first."
docker compose version >/dev/null 2>&1 ||
    stop "Install Docker with Compose first: https://docs.docker.com/engine/install/"
docker info >/dev/null 2>&1 || stop "Docker is not running, or this user may not use it. Try sudo."

memory=$(awk '/^MemTotal/ {print int($2 / 1024)}' /proc/meminfo 2>/dev/null || echo 99999)
[ "$memory" -ge 3500 ] || echo "Note: this server has $memory MB of memory. 4 GB is recommended."
free=$(df -Pm . | awk 'NR == 2 {print $4}')
[ "$free" -ge 5000 ] || stop "Only $free MB of disk is free. Free up at least 5 GB."

if [ ! -f .env ]; then
    domain=${1:-}
    [ -n "$domain" ] || stop "Give the domain name: scripts/deploy.sh transit.example.org"
    case $domain in
    *[!A-Za-z0-9.-]*) stop "Give only the domain name, without https:// or a path." ;;
    esac
    printf 'SITE_ADDRESS=%s\nBIND=0.0.0.0\nHTTP_PORT=80\nHTTPS_PORT=443\n' "$domain" >.env
    echo "Wrote .env for $domain."
elif [ -n "${1:-}" ] && ! grep -qx "SITE_ADDRESS=$1" .env; then
    stop ".env is already set up for another address. Change SITE_ADDRESS there first."
fi
domain=$(sed -n 's/^SITE_ADDRESS=//p' .env | tail -n 1)
[ -n "$domain" ] || stop "Set SITE_ADDRESS in .env first."
if [ "$domain" != localhost ] && command -v getent >/dev/null; then
    getent hosts "$domain" >/dev/null ||
        stop "$domain has no DNS record yet. Point it to this server, wait a few minutes, and try again."
fi

docker compose up --build --detach
echo "Waiting for the first download of schedules and streets. This takes 2 to 15 minutes."
seen=0
tries=0
until docker compose exec -T app python3 -c \
    "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health', timeout=20)" 2>/dev/null; do
    tries=$((tries + 1))
    [ "$tries" -lt 180 ] || stop "Still no data after 30 minutes. Read: docker compose logs updater"
    failed=$(docker compose logs --no-log-prefix updater | grep -c ': FAILED' || true)
    if [ "$failed" -gt "$seen" ]; then
        docker compose logs --no-log-prefix updater | grep ': FAILED' | tail -n +"$((seen + 1))"
        echo "The updater tries again within 15 minutes. Still waiting."
        seen=$failed
    fi
    sleep 10
done

# The map background is the last download.
tries=0
until docker compose exec -T app python3 -c \
    "import json, sys, urllib.request as u; sys.exit(not json.load(u.urlopen('http://127.0.0.1:8000/api/config', timeout=20))['map'])" 2>/dev/null; do
    tries=$((tries + 1))
    [ "$tries" -lt 90 ] || stop "The site works, but its map background did not arrive. Read: docker compose logs updater"
    sleep 10
done

if [ "$domain" = localhost ]; then
    CA_FILE=$(mktemp)
    export CA_FILE
    trap 'rm -f "$CA_FILE"' EXIT
    docker compose cp proxy:/data/caddy/pki/authorities/local/root.crt "$CA_FILE" >/dev/null
fi
# A new certificate can take a minute.
tries=0
until curl --silent --fail ${CA_FILE:+--cacert "$CA_FILE"} --output /dev/null "https://$domain/api/health"; do
    tries=$((tries + 1))
    [ "$tries" -lt 24 ] || stop "https://$domain does not answer. Read: docker compose logs proxy"
    sleep 5
done
sh scripts/check-site.sh "https://$domain"
docker compose exec -T updater transit-points terms | grep -E '^[a-z_]+: ' || true
echo "The site is online: https://$domain"
