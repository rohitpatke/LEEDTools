# Security review, December 2026

A review of version 1.0.0 by its author, Claude, against the project's security and privacy
requirements. It is not an independent audit or a penetration test.

## Found and fixed

| Problem | Fix |
| --- | --- |
| Many visitors at once could tie up every server thread, because waiting reports and calculations had no total limit | At most 4 calculations and 2 reports run together, a few wait, the rest are told to try again |
| An unplanned error could write its message, and so an address, to the log, and its reply had no security headers | Only the error's type and place are logged, and every reply has the headers |
| A damaged feed that failed in an unforeseen way could stop the whole update | Any failure keeps the last good copy, and each source updates in its own process |
| Two updates of one source could overlap, and a killed one left files behind | One update per source at a time, and leftovers are cleared |
| HSTS covered all subdomains of the site's domain, which could break unrelated ones | It covers only the site's own host |
| A visitor closing the connection mid-request was logged as an error | It is ignored |

## Checked

| Requirement | How |
| --- | --- |
| Server-side validation | Tests for types, lengths, coordinates, versions, unknown fields and oversized bodies |
| Allowlist, timeouts, size limits | Tests for other hosts, schemes, ports, credentials, redirects and large downloads |
| Hostile feeds | Tests for path traversal, zip bombs, duplicate and missing files, bad columns and hostile text |
| PDF cannot load anything | Ten ways of loading a file or address are tried, and markup in names stays plain text |
| PDF uses only the stored result | Requests with a score, HTML or an unknown id are refused |
| Rate limits | Tests, and tried through the proxy with forged `X-Forwarded-For` headers, which had no effect |
| Slow requests | A request that stalls is closed after 10 seconds |
| HTTPS | Tried with a local certificate: HTTP redirects, and HSTS is sent |
| No addresses in logs | Tests, and the container logs searched after real calculations |
| Secrets | Gitleaks over every commit: none found. The app needs none |
| Dependencies | pip-audit and npm audit. One open advisory, below |

## Risk that is left

- **Pillow, CVE-2026-137940.** Installed because WeasyPrint needs it. The bug is in `ImageMath`,
  which neither uses here, and reports contain no images. No fixed version exists yet. When
  Dependabot proposes one, take it and remove the exception from `.github/workflows/security.yml`.
- **A large attack.** Limits are per server and held in memory. A flood from many networks needs
  protection in front of the server.
- **Reports can read the server's files in principle.** The report process blocks all loading, but
  runs as the same user as the app. The container holds no secrets and is read-only.
- **NYC GeoSearch sees the addresses** that people type. The page says so.
- **Outgoing traffic is limited by the app,** not by a firewall. The deployment guide lists the
  hosts, for those who want one.
