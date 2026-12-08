# Iceberg Toolkit (QGIS plugin)

Read, export, and version-edit [Apache Iceberg](https://iceberg.apache.org/) geospatial
tables from QGIS.

Iceberg v3 tables carry native geometry columns and their whole edit history as
snapshots — and a static table needs no catalog server at all: a table is just a
`metadata.json` URL on object storage or local disk. This plugin makes those tables
first-class citizens in QGIS: open one from a URL, look at any point in its history,
and (eventually) edit it with normal QGIS tools and commit your changes as a new
snapshot that anyone's engine can read.

**Status: early and moving fast (v0.1 in progress).** The read path works end to end
against real tables; export and editing are designed but not built. The roadmap:

| Version | What it does |
|---|---|
| v0.1 | Open a table by `metadata.json` or STAC URL, scoped to an extent, as a local layer — with one-click DuckDB setup and project save/restore |
| v0.2 | Snapshot history panel, time travel, two-snapshot map diffs; preset table tabs; Iceberg REST catalog browsing in the Browser panel |
| v0.3 | Export QGIS layers to Iceberg v3 tables and publish to S3 (via [geoparquet-io](https://github.com/geoparquet/geoparquet-io)) |
| v0.4 | Versioned editing: check out a snapshot, edit with normal QGIS tools, commit as a new snapshot |

Versioning model: linear snapshots plus tags (no branches). Restores and reverts always
create new snapshots; history is never rewritten.

## Try it

The plugin is not on the QGIS plugin repository yet. From a checkout:

```bash
git clone https://github.com/cholmes/qgis-iceberg.git
cd qgis-iceberg
python scripts/dev_install.py   # symlinks the plugin into your QGIS profile(s)
```

Restart QGIS, enable **Iceberg Toolkit** in the Plugin Manager, then hit the
toolbar button (or *Plugins ▸ Iceberg Toolkit ▸ Add Iceberg Table…*). Paste a
raw Iceberg `metadata.json` URL or a STAC collection with iceberg assets, or
switch to the *Saved tables* tab for ready-to-load public tables — the
[iceberg-testbed](https://data.source.coop/portolan-mirrors/iceberg-testbed/catalog.json)
singles, its versioned tables, and the
[iceberg-go geo test fixtures](https://data.source.coop/c-loftus/iceberg-geo-test-fixtures/catalog.json).
The saved tables are yours: edit groups and entries on the plugin's page in
*Settings ▸ Options* (the gear button in the dialog takes you there). For big
tables, check *Only the current map view* and/or set a row limit; the testbed's
largest table has 58 million rows.

Have a real Iceberg catalog (Polaris, Lakekeeper, Cloudflare R2 Data Catalog,
S3 Tables, ...)? In the Browser panel, right-click **Iceberg Catalogs ▸ New
Catalog Connection…**, point it at the REST endpoint (with an optional warehouse
and bearer token), and browse namespaces and tables; a double click loads a
table.

### DuckDB setup

[DuckDB](https://duckdb.org) >= 2.0 (with its `iceberg`, `httpfs`, and `spatial`
extensions) is the query engine, and the plugin sets it up for you: if none is found,
the dialog shows an **Install DuckDB** button.

- **Windows / Linux**: installs the `duckdb` wheel into QGIS's Python with pip, so
  queries run in-process. If pip can't (externally managed Python, no pip), it falls
  back to the download below automatically.
- **macOS**: the official QGIS builds' hardened runtime refuses pip-installed binary
  wheels outright, so the plugin downloads the official `duckdb` CLI binary from the
  pinned GitHub release, verifies its SHA-256 against checksums recorded in the
  plugin's source, and runs it as a sidecar process.

Already have a `duckdb` >= 2.0 on your PATH, or a pip-installed one in QGIS's Python?
The plugin finds and uses it; nothing is installed.

## How it works

Opening a table materializes it (scoped by extent, columns, and row limit) into a
local GeoPackage scratch copy via DuckDB's `iceberg_scan`, which QGIS renders with
all its usual speed — and that same copy becomes the editing working copy later,
[Kart](https://kartproject.org/)-style. Snapshot history, schema, and tags come
straight from the table's own `metadata.json`; no catalog service is ever contacted.

Design decisions and the platform findings behind them (why materialize, why a
plugin-own committer, why the macOS sidecar) are written up in
[docs/specs/2026-12-08-iceberg-toolkit-design.md](docs/specs/2026-12-08-iceberg-toolkit-design.md).

## Test data

The [iceberg-testbed](https://data.source.coop/portolan-mirrors/iceberg-testbed/catalog.json)
on Source Cooperative: 13 static Iceberg v3 tables from 87 rows to 58 million, three
CRSs, and a `versioned/` group with real snapshot histories (one table appended daily).

## Development

Dev tooling is [uv](https://docs.astral.sh/uv/)-based:

```bash
uv run pytest                 # headless tests (no QGIS, no network)
uv run pytest -m live         # opt-in tests against the live testbed
uv run ruff check . && uv run ruff format --check .
uv run mypy iceberg_toolkit && uv run lint-imports
uv run bandit -q -r iceberg_toolkit
```

The package splits into `core/` (stdlib-only, vendorable by sibling plugins),
`committer/` (stdlib + fastavro, QGIS-free), `qgis_io/`, and `gui/`, with the
boundaries enforced by import-linter. The layout and vendoring contract follow
[qgis-pmtiles-reader](https://github.com/cholmes/qgis-pmtiles-toolkit) and
[portolan-registry-qgis](https://github.com/portolan-sdi/portolan-registry-qgis) —
see [docs/vendoring.md](docs/vendoring.md). Contributions welcome:
[CONTRIBUTING.md](CONTRIBUTING.md).

## License

Apache-2.0. See [NOTICE](NOTICE) for adapted code.
