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
| v0.3 | Export QGIS layers to Iceberg v3 tables (local export done); publish to S3 / Source Cooperative (next) |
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

Restart QGIS and enable **Iceberg Toolkit** in the Plugin Manager. Iceberg then
appears in two places that show the same thing: an **Iceberg** entry in the
Browser panel, and an **Iceberg** tab in the Data Source Manager (also reachable
from the toolbar button, or *Plugins ▸ Iceberg Toolkit ▸ Add Iceberg Data…*).

### Catalogs, local and remote

A catalog is a set of namespaces holding tables, and that is the only concept
here. It may be a running service — Polaris, Lakekeeper, Cloudflare R2 Data
Catalog, S3 Tables — or a published tree of JSON files, which needs no service
at all. Right-click **Iceberg ▸ New Catalog Connection…** for either; the
actions are the ones every QGIS database connection has, including *Save
Connections…* and *Load Connections…* to hand a colleague a file instead of a
URI. An export withholds bearer tokens unless you tick the box that says so.

**My Catalog** is yours, and it is a real one: a folder of JSON files in your
QGIS profile (movable in *Settings ▸ Options*). Tables you add by URL are
recorded there, grouped however you like — groups are the catalog's namespaces —
so they are listed next time in both the Browser and the Add Iceberg Data tab.
Because it is a genuine static Iceberg catalog, other tools can read it and you
can publish the folder as it stands.

A table you record from somewhere else is a **pointer, not ownership**: that
table's own catalog still holds the authoritative one. Hide tables you do not
want to see (*Show Hidden Tables* brings them back), or remove them from the
catalog, which forgets where a table is and leaves the table alone.

Two public catalogs are there to start with: the
[iceberg-testbed](https://data.source.coop/portolan-mirrors/iceberg-testbed/catalog.json)
and the
[iceberg-go geo test fixtures](https://data.source.coop/c-loftus/iceberg-geo-test-fixtures/catalog.json).

### Working copies

Adding a table does not open it. It copies rows into a GeoPackage on your disk —
the working copy — which is what you then see and edit. The UI says so wherever
it matters, because QGIS's *add layer* normally means a live view and this is
not one. The folder is yours to choose in *Settings ▸ Options*: these are
ordinary GeoPackages, usable in anything.

Choosing a table reads its metadata and states what the copy will hold: the
exact row count (arithmetic over the snapshot summary — no data is read), the
CRS, and one sentence naming the outcome. The Browse list shows row counts for
every table in a namespace, which no built-in QGIS provider does, because for a
real database counting rows is expensive and for an Iceberg table it is free.

By default you get the whole table, however large. Past a million rows the panel
says what that means and pre-selects *Current map view*, with the whole table
still one click away; *Count rows in view* says exactly how much that is before
you commit to it. There is no row limit unless you ask for one.

A row limit is a safety net, not a selection — `LIMIT` with no `ORDER BY` keeps
whichever row groups the parallel scan finished first, which on a spatially
sorted table means complete blocks scattered over the whole extent rather than a
clipped region. The panel says so rather than leaving you to discover it on the
map.

Right-click a layer you added for *Refresh Working Copy at Current Map View* to
copy it again where you are now. Tables with a geometry column wear the Iceberg
icon, tables without one QGIS's attribute-table icon, so you can see what will
land on the map.

To try a catalog without running a service, the testbed's hydrography group
ships a static REST catalog — paste
`https://data.source.coop/portolan-mirrors/iceberg-testbed/hydrography/iceberg-rest`
as the catalog URI, choose *Published files*, and leave warehouse and token
empty.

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

Adding a table materializes it (scoped by extent, columns, and any row limit) into
a local GeoPackage via DuckDB's `iceberg_scan`, which QGIS renders with all its
usual speed — and that copy is the working copy you will commit back later,
[Kart](https://kartproject.org/)-style.

A catalog is read through one walk with two ways in: HTTP for a REST service,
and plain file reads for a published tree. A static catalog is just the REST
protocol's answers written at the paths those requests would use, so the same
parsers serve both. One wrinkle: a filesystem cannot mirror those paths exactly,
because `v1/namespaces` would have to be both the list of namespaces and the
directory holding each one's record — object storage allows that only because
its keys merely look like paths. Local documents therefore carry a `.json`
suffix, and readers accept either name. Snapshot history, schema, and tags come
straight from the table's own `metadata.json`; no catalog service is ever contacted.

Design decisions and the platform findings behind them (why materialize, why a
plugin-own committer, why the macOS sidecar) are written up in
[docs/specs/2026-12-08-iceberg-toolkit-design.md](docs/specs/2026-12-08-iceberg-toolkit-design.md).

## Test data

The [iceberg-testbed](https://data.source.coop/portolan-mirrors/iceberg-testbed/catalog.json)
on Source Cooperative: 28 static Iceberg v3 tables, 72 million rows in all. Its
`standalone/` group holds 13 unrelated tables from 45 rows to 58 million, across five
CRSs, three of them with real snapshot histories (one appended to daily). Its
`hydrography/` group holds 15 NHDPlus HR tables for California that join to each
other — 11 with geometry, 4 attribute-only — reachable both as individual tables and
through a static Iceberg REST catalog that needs no running service.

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
