# Changelog

## v0.0.1

- Repository skeleton: `core`/`committer`/`qgis_io`/`gui` split with
  import-linter contracts, CI, and packaging via qgis-plugin-ci.
- `core/metadata.py`: reads Iceberg v3 `metadata.json` documents — snapshots,
  refs/tags, geometry columns and their CRS.
- Plugin loads and unloads in QGIS with a placeholder menu entry.
