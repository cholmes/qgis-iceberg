"""Opt-in tests against the live iceberg-testbed on Source Cooperative.

Run with ``uv run pytest tests/live -m live``. They need the network and
an in-process duckdb >= 2.0 (the dev group provides one).
"""

from __future__ import annotations

import json
import urllib.request

import pytest

from iceberg_toolkit.core import catalog, diff, metadata, query, restcat, scope
from iceberg_toolkit.qgis_io import duckdb_env, iceberg_layer
from iceberg_toolkit.qgis_io.runner import Runner

pytestmark = pytest.mark.live

BASE = "https://data.source.coop/portolan-mirrors/iceberg-testbed/"
SMALL = BASE + "standalone/ch-aerodromes/collection.json"
VERSIONED = BASE + "standalone/airports-edits/collection.json"
# No geometry column at all: the Browser panel marks these as attribute tables.
ATTRIBUTES_ONLY = BASE + "hydrography/nhd-fcode/collection.json"
REST_CATALOG = BASE + "hydrography/iceberg-rest"


def fetch(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=60) as response:
        return json.load(response)


@pytest.fixture(scope="module")
def runner() -> Runner:
    backend = duckdb_env.probe_inprocess() or duckdb_env.probe_cli()
    if backend is None:
        pytest.skip("no duckdb >= 2.0")
    return Runner(backend)


def resolve(url: str) -> metadata.TableMetadata:
    classified = catalog.classify(fetch(url), url)
    assert classified.table is not None
    table_url = classified.table.metadata_url
    return metadata.parse(fetch(table_url), source_url=table_url)


def test_reads_the_small_table_fully(runner):
    table = resolve(SMALL)
    spec = query.ScanSpec(table.source_url or "", limit=None)
    rows = runner.run(list(query.session_setup_sql()), query.count_sql(spec))
    assert rows == [(87,)]


def test_time_travel_sees_different_counts(runner):
    table = resolve(VERSIONED)
    assert len(table.snapshots) >= 2
    counts = []
    for snapshot in (table.snapshots[0], table.snapshots[-1]):
        spec = query.ScanSpec(table.source_url or "", snapshot_id=snapshot.snapshot_id)
        rows = runner.run(list(query.session_setup_sql()), query.count_sql(spec))
        counts.append(rows[0][0])
    assert counts[0] != counts[1]


def test_diffs_two_snapshots_of_the_versioned_table(runner):
    table = resolve(VERSIONED)
    spec = diff.DiffSpec(
        metadata_url=table.source_url or "",
        old_snapshot_id=table.snapshots[0].snapshot_id,
        new_snapshot_id=table.snapshots[-1].snapshot_id,
        # Compare only columns both snapshots' schemas hold: time travel
        # reads an old snapshot with its own schema (columns_at).
        key_columns=("id",),
        compare_columns=("name", "geometry"),
    )
    setup = list(query.session_setup_sql())
    (counts,) = runner.run(setup, diff.summary_sql(spec))
    added, removed, changed = counts
    # The history holds appends and a delete between these two snapshots.
    assert added > 0
    assert removed > 0
    assert changed >= 0
    (added_rows,) = runner.run(setup, f"SELECT count(*) FROM ({diff.added_sql(spec)})")
    assert added_rows[0] == added


def test_materializes_a_geopackage(runner, tmp_path):
    table = resolve(SMALL)
    spec = query.ScanSpec(
        table.source_url or "",
        exclude_columns=tuple(
            column.name
            for column in table.columns
            if not isinstance(column.type, str) and not column.is_geometry
        ),
    )
    gpkg = tmp_path / "out.gpkg"
    statements = list(query.session_setup_sql())
    statements.append(
        query.copy_gpkg_sql(spec, str(gpkg), layer_name="aerodromes", srs="EPSG:4326")
    )
    runner.run(statements)
    assert gpkg.stat().st_size > 10_000


def test_the_attribute_table_has_no_geometry_column():
    table = resolve(ATTRIBUTES_ONLY)
    assert table.columns
    assert table.geometry_columns == ()


def test_the_hydrography_rest_catalog_lists_its_tables():
    config = fetch(restcat.config_url(restcat.normalized_base(REST_CATALOG)))
    prefix = restcat.prefix_of(config)
    base = restcat.normalized_base(REST_CATALOG)
    namespaces = restcat.parse_namespaces(fetch(restcat.namespaces_url(base, prefix)))
    assert namespaces
    tables = restcat.parse_tables(fetch(restcat.tables_url(base, prefix, namespaces[0])))
    assert len(tables) == 15


# -- scope: counts without a scan, and bbox filters that land ------------

PROJECTED = BASE + "standalone/east-hampton-flood-zones/collection.json"


def test_the_row_count_comes_from_metadata_alone():
    # No scan: arithmetic over the snapshot summary, checked against the
    # count the collection states.
    table = resolve(SMALL)
    assert table.row_count == 87


def test_the_row_count_subtracts_deletes_on_a_merge_on_read_table():
    table = resolve(VERSIONED)
    assert table.current_snapshot.total_records > table.row_count
    assert table.row_count == 2290


def test_the_metadata_row_count_matches_an_actual_count(runner):
    table = resolve(VERSIONED)
    spec = query.ScanSpec(table.source_url or "", limit=None)
    rows = runner.run(list(query.session_setup_sql()), query.count_sql(spec))
    assert rows == [(table.row_count,)]


def test_a_lon_lat_bbox_filters_a_projected_table(runner):
    # EPSG:2263, US survey feet: before the bbox was reprojected, this
    # filter matched nothing at all.
    table = resolve(PROJECTED)
    assert table.geometry_columns[0].crs == "EPSG:2263"
    spec = iceberg_layer.build_spec(
        table,
        snapshot_id=None,
        bbox=query.BBox(-72.3, 40.9, -72.1, 41.0),
        limit=None,
    )
    assert "ST_Transform" in query.select_sql(spec)
    (count,) = runner.run(list(query.session_setup_sql()), query.count_sql(spec))
    assert 0 < count[0] < table.row_count


def test_a_bbox_count_scopes_a_big_table(runner):
    table = resolve(BASE + "hydrography/nhd-flowline/collection.json")
    assert table.row_count == 1_943_065
    inside = iceberg_layer.count_in_bbox(runner, table, query.BBox(-122.6, 37.2, -121.6, 38.2))
    # A Bay Area window: far fewer rows than the state, and well under the
    # default limit, so a view-scoped load returns all of them.
    assert 0 < inside < scope.DEFAULT_LIMIT
