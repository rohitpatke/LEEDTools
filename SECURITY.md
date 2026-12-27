# Security

## Report a problem

Please report privately: open the repository's **Security** tab and choose **Report a
vulnerability**. If that button isn't there, open an issue that says only that you have a security
report, with no details, and a maintainer will arrange a private way to send it.

Say what you did, what happened and what you expected. Leave out real addresses of your projects.

Only the latest release gets fixes.

## What the app does to stay safe

- **Input:** every request is checked on the server for type, length, New York City bounds and
  allowed LEED versions. Bodies over 4 KB are refused.
- **Outside services:** only the server contacts them, only hosts on an allowlist, over HTTPS, with
  time and size limits. Redirects are checked against the same list.
- **Downloaded data is untrusted:** only known file names are unpacked, unzipped size is capped,
  columns are checked, and all text is escaped. A failed update leaves the last good copy in place.
- **PDF:** made from the server's stored result by a separate, limited process that cannot load
  files or web addresses.
- **Results:** kept in memory only, under unguessable ids, for one hour.
- **Limits:** address search, calculations and reports are limited per visitor and in total.
- **Browser:** strict Content Security Policy, HSTS, nosniff, and no access from other sites.
- **Privacy:** no accounts, cookies or analytics. Addresses are never logged or put in this app's
  URLs. They are sent to the city's address search, NYC GeoSearch, which has them in its URL.
- **Containers:** no root in the app, read-only files, no Linux capabilities, memory limits. Only
  the updater can write data.
- **Supply chain:** pinned dependencies, base images and CI actions. Dependency and secret scans
  run on every change and every week.

[docs/security-review.md](docs/security-review.md) lists what was checked, what was fixed and what
risk is left.
