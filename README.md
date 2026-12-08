# Iceberg Toolkit (QGIS plugin)

Read, export, and version-edit [Apache Iceberg](https://iceberg.apache.org/) geospatial
tables from QGIS. Works with static, catalog-free Iceberg v3 tables with native geometry
columns — a table is just a `metadata.json` URL on object storage or local disk. No
catalog server needed.

**Status: pre-release skeleton (v0.0.x).** The roadmap:

| Version | What it does |
|---|---|
| v0.1 | Open a table by `metadata.json` or STAC URL, scoped to an extent, as a local layer |
| v0.2 | STAC catalog browsing, snapshot history panel, time travel, two-snapshot diffs |
| v0.3 | Export QGIS layers to Iceberg v3 tables and publish to S3 (via [geoparquet-io](https://github.com/geoparquet/geoparquet-io)) |
| v0.4 | Versioned editing: check out a snapshot, edit with normal QGIS tools, commit as a new snapshot |

Versioning model: linear snapshots plus tags (no branches). Restores and reverts always
create new snapshots; history is never rewritten.

## How it works

DuckDB (>= 2.0, with its `iceberg`, `httpfs`, and `spatial` extensions) is the query
engine. Tables materialize into a local GeoPackage scratch copy that QGIS renders —
and that same copy becomes the editing working copy later, Kart-style. Snapshot
history comes from the table's own `metadata.json`.

Note for macOS QGIS 4.x: the official QGIS build's hardened runtime cannot load
pip-installed binary wheels in-process, so DuckDB runs in a sidecar process there.
See `docs/specs/2026-12-08-spike-findings.md`.

## Test data

The [iceberg-testbed](https://data.source.coop/portolan-mirrors/iceberg-testbed/catalog.json)
on Source Cooperative: 13 static Iceberg v3 tables from 87 rows to 58 million, three
CRSs, and three tables with snapshot histories (one appended daily).

## Development

```bash
uv run pytest tests/core      # headless core tests
uv run ruff check . && uv run mypy && uv run lint-imports
uv run pytest -m live         # opt-in tests against the live testbed
```

The package splits into `core/` (stdlib-only, vendorable), `committer/` (stdlib +
fastavro, QGIS-free), `qgis_io/`, and `gui/`, enforced by import-linter. The layout
and vendoring contract follow
[qgis-pmtiles-reader](https://github.com/cholmes/qgis-pmtiles-toolkit) and
[portolan-registry-qgis](https://github.com/portolan-sdi/portolan-registry-qgis).

## License

Apache-2.0. See NOTICE for adapted code.
