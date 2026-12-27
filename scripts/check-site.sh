#!/bin/sh
# Checks a running site from the outside, as a visitor would use it.
#   scripts/check-site.sh https://transit.example.org
# Set CA_FILE to trust a private certificate, for example when testing on localhost.
set -eu

site=${1:?Give the address of the site, such as https://transit.example.org}
site=${site%/}
address=${CHECK_ADDRESS:-89 East 42 Street, Manhattan}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

get() { curl --silent --show-error --max-time 120 ${CA_FILE:+--cacert "$CA_FILE"} "$@"; }
pass() { echo "ok    $1"; }
fail() {
    echo "FAIL  $1" >&2
    exit 1
}

get --fail --output "$work/health" "$site/api/health" || fail "the app is not ready"
pass "the app is running and has data"

get --fail --dump-header "$work/headers" --output "$work/page" "$site/" || fail "the page does not open"
grep -q '<title>NYC Transit Points Estimator' "$work/page" || fail "this is another page"
grep -qi "^content-security-policy: default-src 'none'" "$work/headers" || fail "no Content-Security-Policy"
grep -qi '^x-content-type-options: nosniff' "$work/headers" || fail "no nosniff header"
if grep -qi '^set-cookie:' "$work/headers"; then fail "the page sets a cookie"; fi
pass "the page opens with its security headers"

case $site in
https://*)
    grep -qi '^strict-transport-security:' "$work/headers" || fail "no Strict-Transport-Security"
    case ${site#https://} in
    *:*) ;; # a port of its own, so there is no matching http:// address to try
    *)
        to=$(get --output /dev/null --write-out '%{redirect_url}' "http://${site#https://}/")
        case $to in https://*) ;; *) fail "http:// does not lead to https://" ;; esac
        ;;
    esac
    pass "the connection is encrypted, and http:// leads to https://"
    ;;
esac

code=$(get --output /dev/null --write-out '%{http_code}' --range 0-99 "$site/tiles/nyc.pmtiles")
[ "$code" = 206 ] || fail "the map background does not load (HTTP $code)"
pass "the map background loads"

get --fail --header 'Content-Type: application/json' --output "$work/result" \
    --data "{\"version\": \"v5\", \"address\": \"$address\"}" "$site/api/calculate" ||
    fail "the calculation did not run"
id=$(grep -o '"result_id": *"[^"]*"' "$work/result" | tail -n 1 | cut -d '"' -f 4)
[ -n "$id" ] || fail "the calculation gave no result: $(tail -n 1 "$work/result" | cut -c 1-300)"
points=$(grep -o '"points": *[0-9]*' "$work/result" | head -n 1 | grep -o '[0-9]*$')
pass "an address can be scored ($address: $points points under v5)"

get --fail --header 'Content-Type: application/json' --output "$work/report.pdf" \
    --data "{\"result_id\": \"$id\"}" "$site/api/report" || fail "the PDF was not made"
[ "$(head -c 5 "$work/report.pdf")" = "%PDF-" ] || fail "the report is not a PDF"
pass "its PDF report downloads"
