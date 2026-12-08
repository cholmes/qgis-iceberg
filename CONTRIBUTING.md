# Contributing

Thanks for your interest! Issues and pull requests are welcome.

## Setup

[uv](https://docs.astral.sh/uv/) manages everything:

```bash
git clone https://github.com/cholmes/qgis-iceberg.git
cd qgis-iceberg
uv sync
uv run pytest        # should pass out of the box, no QGIS needed
```

To run the plugin in QGIS while you work, `python scripts/dev_install.py` symlinks
the package into your QGIS profile(s); restart QGIS (or use the Plugin Reloader
plugin) to pick up changes.

## Before you open a PR

CI runs exactly these; green locally means green there:

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy iceberg_toolkit
uv run lint-imports
uv run bandit -q -r iceberg_toolkit
```

A few conventions worth knowing up front:

- **Layering is enforced.** `core/` imports only the stdlib; `committer/` adds
  fastavro/pyarrow; `qgis_io/` may import QGIS but not the GUI; `gui/` sits on top.
  import-linter will fail the build on a crossing. QGIS imports in `qgis_io`/`gui`
  go inside functions so every module imports headless.
- **Relative imports everywhere** inside the package, and settings/property keys and
  i18n are injectable — this is the vendoring contract
  ([docs/vendoring.md](docs/vendoring.md)) that lets sibling plugins embed `core/`.
- **Tests are headless by default.** Tests that need the network and the live
  testbed carry the `live` marker and are opt-in (`uv run pytest -m live`).
- **Security waivers live in source.** When a `# noqa: S...` is justified, pair it
  with a `# nosec` comment and the reason, so the plugins.qgis.org scanner sees it.
- **No history rewriting, no deletes in the UI** — the plugin's versioning model is
  append-only, and the code should stay that way too.

## License

Apache-2.0. By contributing you agree your contributions are licensed the same way.
Adapted third-party code is tracked in [NOTICE](NOTICE); if you adapt code from
elsewhere, add it there with its license.
