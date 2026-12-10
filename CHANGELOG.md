# Changelog

## Unreleased

- One notion of a catalog, local or remote. Catalogs, "saved tables" and
  pasted URLs were three unrelated models with no shared type, storage or
  editor; now there is a single `Connection`, and a user's own group of
  tables is a static catalog they own whose namespaces are the groups.
  An **Iceberg** root in the Browser lists every catalog, with the
  actions a QGIS database connection has - new, edit, duplicate, remove,
  refresh - plus *Save Connections…* / *Load Connections…* in our own
  exchange file, since QGIS's dialog takes a closed list of providers.
  An export withholds bearer tokens unless asked.
- **My Catalog** is a real static Iceberg catalog: a folder of JSON files
  laid out as REST responses, so other tools can read it and the folder
  publishes as it stands. Its location is settable in Options. Tables you
  add by URL are recorded there; tables can be hidden or removed from the
  catalog, and removal forgets a pointer rather than touching any data.
  A table recorded from elsewhere is marked as a reference, because its
  own catalog still holds the authoritative pointer.
- **Add Iceberg Data** is now a tab in the Data Source Manager, beside
  PostgreSQL and GeoPackage, and the toolbar button hosts the same widget
  in a window - one implementation, two homes. Its Browse list shows the
  row count of every table in a namespace, which no built-in provider
  does: for a real database that count is expensive, and for an Iceberg
  table it is arithmetic over the snapshot summary.
- Say **working copy** and mean it. Adding a table copies rows into a
  GeoPackage on disk rather than opening the table, and the wording now
  says so everywhere, since QGIS's *add layer* otherwise promises a live
  view. The folder is settable in Options, because these are ordinary
  GeoPackages worth reaching from other tools.
- No row limit unless you ask for one. The whole table is the default at
  any size; past a million rows the panel states the cost and
  pre-selects the current map view, with the whole table one click away.
- A STAC `catalog.json` now browses as a tree instead of erroring: the
  child-link walk had been written, tested and never wired to anything.
- A `current-snapshot-id` of -1 reads as an empty table rather than an
  error. The spec omits the key; writers in the wild use -1.
- Saved tables are no longer edited in Options: the page is three
  locations and the DuckDB path. Existing profiles keep their catalogs
  and their saved tables, which become groups in My Catalog.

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
  token), expand namespaces, double-click a table to load it. A table
  with no geometry column shows QGIS's attribute-table icon instead of
  the Iceberg one, and every table's tooltip names its geometry columns
  and their CRS.
- Loads say what they will read before they run. A table's exact row
  count comes free from its snapshot summary (records minus delete
  files), so the add dialog states the size, the CRS and the outcome on
  selection; a table that fits under the row limit loads whole, with no
  LIMIT in the query. *Count rows in view* measures a map view before
  you commit to it — the one number that costs a real read.
- A row limit no longer truncates silently. The dialog and the message
  bar both say when it bit, and that rows over a bare limit are blocks
  scattered across the table rather than a region, because `LIMIT` with
  no `ORDER BY` keeps whichever row groups the parallel scan finished
  first.
- Browser double-click loads a table whole when it fits, and scoped to
  the current map view when it does not, instead of silently taking the
  first 500,000 rows. Loaded layers gain a *Reload at Current Map View*
  entry in their context menu.
- Fixed: a map-view filter against a table whose geometry is in a
  projected CRS matched no rows at all — the canvas rectangle was passed
  as lon/lat degrees against, say, EPSG:2263 feet. The rectangle is now
  reprojected into the table's CRS in SQL.
- Saved tables follow the testbed's new three-group layout: 13
  standalone tables, the 15 NHDPlus HR hydrography tables for
  California, and the iceberg-go geospatial fixtures.

## v0.0.1

- Repository skeleton: `core`/`committer`/`qgis_io`/`gui` split with
  import-linter contracts, CI, and packaging via qgis-plugin-ci.
- `core/metadata.py`: reads Iceberg v3 `metadata.json` documents — snapshots,
  refs/tags, geometry columns and their CRS.
- Plugin loads and unloads in QGIS with a placeholder menu entry.
