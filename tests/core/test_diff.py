"""The diff builders return plain SQL text, so they test headless."""

from __future__ import annotations

import pytest

from iceberg_toolkit.core import diff

SPEC = diff.DiffSpec(
    metadata_url="https://example.com/t/metadata/v3.metadata.json",
    old_snapshot_id=111,
    new_snapshot_id=222,
    key_columns=("id",),
    compare_columns=("name", "geometry"),
)


def test_a_diff_needs_a_key():
    with pytest.raises(diff.DiffError, match="key column"):
        diff.DiffSpec("u", 1, 2, key_columns=())


def test_a_key_column_cannot_also_be_compared():
    with pytest.raises(diff.DiffError, match="repeated"):
        diff.DiffSpec("u", 1, 2, key_columns=("id",), compare_columns=("id", "name"))


def test_added_reads_new_keys_missing_from_old():
    sql = diff.added_sql(SPEC)
    assert "snapshot_from_id=222" in sql
    assert "snapshot_from_id=111" in sql
    assert "ANTI JOIN" in sql
    assert 'USING ("id")' in sql
    assert sql.startswith("SELECT n.*")


def test_removed_reads_old_keys_missing_from_new():
    sql = diff.removed_sql(SPEC)
    assert sql.startswith("SELECT o.*")
    assert "ANTI JOIN" in sql


def test_changed_compares_every_compare_column():
    sql = diff.changed_sql(SPEC)
    assert '"name" IS DISTINCT FROM' in sql
    assert '"geometry" IS DISTINCT FROM' in sql
    assert sql.startswith("SELECT n.*")
    assert diff.changed_sql(SPEC, side="old").startswith("SELECT o.*")


def test_changed_with_nothing_to_compare_is_empty():
    bare = diff.DiffSpec("u", 1, 2, key_columns=("id",))
    assert "WHERE false" in diff.changed_sql(bare)
    assert "AND false" in diff.summary_sql(bare)


def test_changed_rejects_unknown_sides():
    with pytest.raises(diff.DiffError, match="side"):
        diff.changed_sql(SPEC, side="sideways")


def test_summary_counts_all_three_statuses():
    sql = diff.summary_sql(SPEC)
    assert "AS added" in sql
    assert "AS removed" in sql
    assert "AS changed" in sql
    assert "FULL JOIN" in sql
    # Materialized sides dodge a DuckDB 2.0 binder bug; see summary_sql.
    assert sql.startswith("WITH n AS MATERIALIZED")


def test_quoting_survives_hostile_names():
    spec = diff.DiffSpec(
        metadata_url="https://example.com/o'brien.metadata.json",
        old_snapshot_id=1,
        new_snapshot_id=2,
        key_columns=('we"ird',),
    )
    sql = diff.added_sql(spec)
    assert "o''brien" in sql
    assert '"we""ird"' in sql


def test_copy_wraps_a_select_for_gdal():
    sql = diff.copy_diff_gpkg_sql("SELECT 1", "/tmp/d.gpkg", "added", "EPSG:4326")
    assert sql.startswith("COPY (SELECT 1) TO '/tmp/d.gpkg'")
    assert "LAYER_NAME 'added'" in sql
    assert "SRS 'EPSG:4326'" in sql


def test_guess_key_prefers_identifier_fields():
    assert diff.guess_key_columns(("osm_id",), ("id", "osm_id")) == ("osm_id",)


def test_guess_key_falls_back_to_conventional_id_columns():
    assert diff.guess_key_columns((), ("name", "FID", "geometry")) == ("FID",)
    assert diff.guess_key_columns((), ("name", "geometry")) == ()


def test_comparable_columns_keeps_the_shared_non_key_columns():
    old = ("id", "name", "geometry")
    new = ("id", "name", "review_note", "geometry")
    assert diff.comparable_columns(old, new, ("id",)) == ("name", "geometry")
