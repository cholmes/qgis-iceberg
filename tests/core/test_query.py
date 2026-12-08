from __future__ import annotations

import pytest

from iceberg_toolkit.core import query
from iceberg_toolkit.core.query import BBox, QueryError, ScanSpec

URL = "https://example.test/t/metadata/v3.metadata.json"


def test_plain_select_reads_everything():
    assert query.select_sql(ScanSpec(URL)) == f"SELECT * FROM iceberg_scan('{URL}')"


def test_snapshot_pins_the_scan():
    sql = query.select_sql(ScanSpec(URL, snapshot_id=612934733717129912))
    assert "snapshot_from_id=612934733717129912" in sql


def test_column_subset_and_exclusion():
    assert query.select_sql(ScanSpec(URL, columns=("a", "geometry"))).startswith(
        'SELECT "a", "geometry" FROM'
    )
    assert 'SELECT * EXCLUDE ("bbox") FROM' in query.select_sql(
        ScanSpec(URL, exclude_columns=("bbox",))
    )


def test_bbox_filters_with_st_intersects():
    sql = query.select_sql(ScanSpec(URL, bbox=BBox(5.9, 45.8, 10.5, 47.8), geometry_column="geom"))
    assert 'WHERE ST_Intersects("geom", ST_MakeEnvelope(5.9, 45.8, 10.5, 47.8))' in sql


def test_limit_caps_the_rows():
    assert query.select_sql(ScanSpec(URL, limit=500)).endswith("LIMIT 500")
    with pytest.raises(QueryError):
        query.select_sql(ScanSpec(URL, limit=-1))


def test_quoting_defuses_hostile_names():
    sql = query.select_sql(ScanSpec("x'; DROP TABLE t; --", columns=('a"b',)))
    assert "iceberg_scan('x''; DROP TABLE t; --')" in sql
    assert '"a""b"' in sql
    with pytest.raises(QueryError):
        query.sql_ident("a\x00b")


def test_count_wraps_the_same_select():
    spec = ScanSpec(URL, limit=10)
    assert query.count_sql(spec) == f"SELECT count(*) FROM ({query.select_sql(spec)})"


def test_copy_writes_a_geopackage_layer():
    sql = query.copy_gpkg_sql(
        ScanSpec(URL, exclude_columns=("bbox",)),
        "/tmp/out.gpkg",
        layer_name="airports",
        srs="EPSG:4326",
    )
    assert sql.startswith("COPY (SELECT")
    assert "TO '/tmp/out.gpkg'" in sql
    assert "DRIVER 'GPKG'" in sql
    assert "LAYER_NAME 'airports'" in sql
    assert "SRS 'EPSG:4326'" in sql


def test_copy_without_srs_records_none():
    sql = query.copy_gpkg_sql(ScanSpec(URL), "/tmp/out.gpkg", layer_name="t", srs=None)
    assert "SRS" not in sql


def test_session_setup_loads_the_three_extensions():
    setup = query.session_setup_sql()
    assert "LOAD iceberg" in setup
    assert "LOAD httpfs" in setup
    assert "LOAD spatial" in setup
    assert setup[-1] == "SET geometry_always_xy = true"
