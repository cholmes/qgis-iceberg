"""Opt-in tests against the live iceberg-testbed on Source Cooperative.

Run with ``uv run pytest tests/live -m live``. They need the network and
an in-process duckdb >= 2.0 (the dev group provides one).
"""

from __future__ import annotations

import json
import urllib.request

import pytest

from iceberg_toolkit.core import catalog, diff, metadata, query
from iceberg_toolkit.qgis_io import duckdb_env
from iceberg_toolkit.qgis_io.runner import Runner

pytestmark = pytest.mark.live

BASE = "https://data.source.coop/portolan-mirrors/iceberg-testbed/"
SMALL = BASE + "single-snapshot/ch-aerodromes/collection.json"
VERSIONED = BASE + "versioned/airports-edits/collection.json"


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
