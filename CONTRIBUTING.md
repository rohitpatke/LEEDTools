# Contributing

Thank you for helping. For anything larger than a small fix, please open an issue first.
Report security problems as [SECURITY.md](SECURITY.md) describes, not in an issue.

## Two rules above all

1. **Never invent transit data or LEED rules.** Link the official source in your pull request.
2. **If something is ambiguous, make it a setting.** Add it to `settings.yaml` with the
   choice that claims less service as its default and a plain sentence that says why. It then appears in every
   result and report by itself.

## Set up

Follow "Work on the code" in the [README](README.md), then check your change:

```sh
uv run ruff check && uv run ruff format --check && uv run pytest
cd web && npx prettier --check src e2e *.ts && npm run build && npm run e2e
```

Tests use a made-up city, so they need no downloads. Add a test for each change in behavior.

## Common changes

- **LEED thresholds or distances:** edit `leed_rules.yaml` and raise `rules_version`. Every tier
  must keep its tests at one below, equal and one above.
- **Golden answers:** never change a number in `tests/golden/` to make a test pass. Work it out again
  by hand first.
- **A new agency:** read its terms first. Then add its feed, host and `terms` entry to `feeds.yaml`, and
  remove it from `not_loaded`. Use only official feeds whose terms allow noncommercial use. If someone
  has to accept the terms, set `acceptance: operator`. See [Data terms](docs/data-terms.md). Then run `scripts/cross_check.py`, which recounts
  trips with separate code.
- **Icons:** `modes.json` serves both the page and the PDF. Draw your own. No agency or LEED logos,
  and no agency maps.
- **The page:** keep it usable with only a keyboard, at 320 pixels wide, and in both themes. Color
  must never be the only signal.

Contributions are licensed under the [PolyForm Noncommercial License 1.0.0](LICENSE), like the rest of
the project.
