# Changelog

## Unreleased

- Read path: open a table from a `metadata.json` or STAC collection URL via
  *Layer ▸ Add Iceberg Table…*, scoped by canvas extent and row limit, loaded
  as a local GeoPackage layer. Time travel plumbing (`snapshot_from_id`) is in
  place for the v0.2 history panel.
- Two DuckDB backends behind one cancellable runner: in-process (Windows,
  Linux) and CLI sidecar (macOS, or anywhere a `duckdb` >= 2.0 binary is
  configured or on PATH).
- One-click DuckDB install: pip into QGIS's Python where that works, with an
  automatic fallback (and the only path on macOS) that downloads the official
  duckdb CLI from a pinned release and verifies its SHA-256 before use.
- Project save/restore: layers remember their table, snapshot, and scope; a
  saved project whose scratch GeoPackage is gone re-materializes its layers
  on open.
- Snapshot History dock: list a layer's snapshots with operations, row
  counts, and tags; open any snapshot as a read-only time-travel layer;
  diff two snapshots into green/yellow/red added/changed/removed layers.
- Saved tables in the add dialog (plus a toolbar button): Custom URL
  first, then a grouped list of ready-to-load public test tables,
  edited on the plugin's own page in Settings > Options (the dialog's
  gear button opens it). The options page also holds the DuckDB CLI
  path.
- Export: *Export Layer to Iceberg…* (menu and vector-layer context
  menu) writes any QGIS vector layer as a static, catalog-free Iceberg
  v3 table on disk - saved to GeoPackage, written by DuckDB's Iceberg
  writer through either backend, verified by parsing the metadata it
  wrote. Zstd by default.
- Iceberg REST catalog browsing: an "Iceberg Catalogs" entry in the
  Browser panel; save a connection (URI, optional warehouse and bearer
  token), expand namespaces, double-click a table to load it.

## v0.0.1

- Repository skeleton: `core`/`committer`/`qgis_io`/`gui` split with
  import-linter contracts, CI, and packaging via qgis-plugin-ci.
- `core/metadata.py`: reads Iceberg v3 `metadata.json` documents — snapshots,
  refs/tags, geometry columns and their CRS.
- Plugin loads and unloads in QGIS with a placeholder menu entry.
