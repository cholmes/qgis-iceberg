"""Opt-in export round trip: GeoPackage in, Iceberg v3 table out, scanned back.

Live-marked because loading the spatial and iceberg extensions can hit
the network on a cold cache; everything else is local.
"""

from __future__ import annotations

import json

import pytest

from iceberg_toolkit.core import export, metadata, query
from iceberg_toolkit.qgis_io import duckdb_env, export_layer
from iceberg_toolkit.qgis_io.runner import Runner

pytestmark = pytest.mark.live


@pytest.fixture(scope="module")
def runner() -> Runner:
    backend = duckdb_env.probe_inprocess() or duckdb_env.probe_cli()
    if backend is None:
        pytest.skip("no duckdb >= 2.0")
    return Runner(backend)


def test_a_geopackage_round_trips_through_an_iceberg_table(runner, tmp_path):
    gpkg = tmp_path / "in.gpkg"
    make = (
        "COPY (SELECT i AS id, 'row-' || i AS name, ST_Point(i * 0.5, i * 0.25) AS geom "
        f"FROM range(50) r(i)) TO '{gpkg}' "
        "(FORMAT GDAL, DRIVER 'GPKG', LAYER_NAME 'towns', SRS 'EPSG:4326')"
    )
    runner.run([*query.session_setup_sql(), make])

    out = tmp_path / "table"
    made = export_layer.run(
        runner, export_layer.SavedGpkg(str(gpkg), "towns"), str(out), overwrite=False
    )
    assert made.output_dir == str(out)
    assert made.row_count == 50

    # The written metadata parses as a v3 table with a typed geometry column.
    written = export.written_metadata_path(str(out))
    table = metadata.parse(json.loads(written.read_text()), source_url=written.as_uri())
    names = [column.name for column in table.columns]
    assert "geom" in names
    geom = next(column for column in table.columns if column.name == "geom")
    assert str(geom.type).startswith("geometry")

    # And DuckDB reads the table back whole.
    rows = runner.run(
        list(query.session_setup_sql()),
        f"SELECT count(*), max(id) FROM iceberg_scan('{out}')",
    )
    assert rows == [(50, 49)]

    # Overwrite replaces it rather than refusing.
    again = export_layer.run(
        runner, export_layer.SavedGpkg(str(gpkg), "towns"), str(out), overwrite=True
    )
    assert again.row_count == 50
