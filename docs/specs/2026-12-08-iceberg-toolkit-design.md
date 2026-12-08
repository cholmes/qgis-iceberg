# Iceberg Toolkit design

2026-12-08. Decisions from the design conversation, plus Phase 0 spike findings.

## Intent

A QGIS plugin for Apache Iceberg geospatial tables: read and render them, browse and
time-travel their snapshots, export QGIS layers to new tables, and eventually edit with
commits that land as new snapshots. First-class support for the static, catalog-free
tables Portolan publishes (a table = a `metadata.json` URL); first test target is the
[iceberg-testbed](https://data.source.coop/portolan-mirrors/iceberg-testbed/catalog.json).

## Goals, non-goals

- Goals: read-first usefulness fast; architecture that carries the full edit loop;
  a `core/` sibling plugins (portolan-registry-qgis) can vendor; committer code clean
  enough to donate to geoparquet-io.
- Non-goals (v1): Iceberg branches (linear snapshots + tags only), catalog servers
  (REST/Glue — read support may come later), in-place rendering without
  materialization, auto-merge of concurrent edits.
- Anti-goals: destructive history operations in the UI; a fourth hand-written copy of
  the GeoParquet/DuckDB machinery (vendor gpio's per geoparquet-io#1311).

## Approaches considered

- **Rendering**: materialize to a scratch GeoPackage via DuckDB `iceberg_scan`
  (chosen — proven in portolan's `parquet_layer.py`, and the copy becomes the edit
  working copy) vs. a custom QgsVectorDataProvider (rejected for v1: big lift,
  read-only in practice, slow on 58M-row tables).
- **Commit engine**: plugin-own committer for static tables (chosen — nothing else
  serves catalog-free tables: pyiceberg can't write v3 geometry, apache/iceberg-python#1551;
  DuckDB COPY is create-only, append tracked in duckdb/duckdb-iceberg#1791) vs.
  requiring a catalog server (rejected: can't edit the published static tables) vs.
  deferring the decision (rejected: the owner wants the full loop architected now).
- **Editing model**: Kart-style working copy + explicit commit with the diff computed
  working-copy-vs-base-snapshot (chosen) vs. intercepting QGIS edit signals as the
  source of truth (rejected: transaction-mode signal gaps, out-of-band edits). Signals
  only drive an "uncommitted changes" badge.

## Phase 0 spike findings (2026-12-08, duckdb 2.0.1)

1. **macOS QGIS 4.2 cannot load pip-installed binary wheels in-process.** The official
   QGIS.app (4.2.2/4.2.3) binaries — GUI and bundled `python3.12` — are signed with
   hardened runtime (team `4F7N4UDA22`) and **no** `disable-library-validation`
   entitlement, so dlopen of any wheel not signed by that team fails ("different Team
   IDs"); ad-hoc re-signing does not help. Bundled C extensions (numpy, pyproj) load
   because they carry QGIS's signature. **Consequence: on macOS QGIS 4, DuckDB must run
   out-of-process** — a sidecar (plugin-managed Python venv, or the official duckdb CLI
   binary, downloaded + checksum-verified) spoken to over files/stdio. Windows and
   Linux have no library validation; in-process stays the plan there, confirmed in CI
   containers. Design `qgis_io` around a backend seam from day one. (This supersedes
   the gpq_downloader #203 "shutdown segfault" concern as the main S1 risk — we never
   got far enough in-process to hit it on macOS.)
2. **Read path works.** `iceberg_scan('<https metadata.json URL>')` over
   data.source.coop needs no auth and yields typed `GEOMETRY('OGC:CRS84')` /
   `GEOMETRY('EPSG:…')` columns. `COPY (SELECT * EXCLUDE (bbox) FROM …) TO x.gpkg
   (FORMAT GDAL, DRIVER 'GPKG', SRS …)` works; set `geometry_always_xy=true`.
3. **No file pruning from spatial predicates.** The 58M-row FIRMS point table has no
   bbox struct column, and `ST_XMin(geometry) BETWEEN …` scanned everything (~33 s).
   Phase 1 must prune data files itself from manifest-entry geometry bounds (16-byte
   lower/upper float64 pairs, the format gpio writes) and scan the survivors — the same
   manifest machinery the committer needs.
4. **Time travel works.** `iceberg_scan(url, snapshot_from_id=…)` and
   `snapshot_from_timestamp=…` both select snapshots correctly on the testbed's
   `versioned/` tables.
5. **metadata.json is easy to parse** (now `core/metadata.py`): snapshots with
   operation summaries, refs (main branch + tags), schema with geometry CRS. The
   testbed confirms `v{N}.metadata.json` naming in the wild. STAC collections carry
   `iceberg:metadata_location` and an asset typed `application/vnd.apache.iceberg+json`
   with role `data` — the detection hooks for the catalog browser.
6. **Source Coop honors conditional puts.** `PutObject` with `If-None-Match: *`
   succeeds first and returns **412 PreconditionFailed** on the second — the
   committer's optimistic-concurrency protocol (write `v{N+1}.metadata.json`
   conditionally, lose cleanly) works as designed.
7. Homebrew duckdb 1.4.x refuses v3 geometry ("Unrecognized primitive type") —
   the >= 2.0 floor is real for reads too, not just writes.

## The plan

The full phased plan (bootstrap → spikes → read → export → editing, with testing
strategy and watch items) was approved on 2026-12-08; its content is reflected in
the roadmap table in README.md. Key watch items: duckdb-iceberg append (#1791) and
pyiceberg v3 geometry write (#1551) would let the committer shrink to "write data
files, let the engine commit" — keep `committer/` interfaces plan→files→commit so
it is swappable.

## Licensing

Apache-2.0. portolan-registry-qgis, qgis-pmtiles-reader, geoparquet-io are all
Apache-2.0 and flow freely. qgis_plugin_gpq_downloader is **GPL-2.0-or-later**;
its copyright holder (the author of this repo) agreed on 2026-12-08 to relicense
its code for use here as needed. Any commit that adapts a gpq_downloader file
names that file and cites this decision, so the provenance stays auditable.
`qgis_io/tasks.py` and `duckdb_env.py` were written fresh from the patterns;
`qgis_io/duckdb_install.py` adapts its `duckdb_setup.py` pip machinery under
this agreement (also recorded in NOTICE and that commit's message).
