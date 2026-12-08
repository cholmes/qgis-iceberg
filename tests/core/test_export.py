"""The export builders and checks are pure, so they test headless."""

from __future__ import annotations

import pytest

from iceberg_toolkit.core import export


def test_a_remote_output_refuses():
    with pytest.raises(export.ExportError, match="local"):
        export.require_local_dir("s3://bucket/table")
    with pytest.raises(export.ExportError, match="choose"):
        export.require_local_dir("  ")


def test_a_fresh_target_passes(tmp_path):
    target = tmp_path / "new-table"
    assert export.require_writable_target(str(target), overwrite=False) == target


def test_an_empty_directory_passes(tmp_path):
    assert export.require_writable_target(str(tmp_path), overwrite=False) == tmp_path


def test_an_occupied_target_needs_overwrite(tmp_path):
    (tmp_path / "metadata").mkdir()
    with pytest.raises(export.ExportError, match="Overwrite"):
        export.require_writable_target(str(tmp_path), overwrite=False)
    assert export.require_writable_target(str(tmp_path), overwrite=True) == tmp_path


def test_overwrite_still_refuses_a_non_table(tmp_path):
    (tmp_path / "family-photos.txt").write_text("precious")
    with pytest.raises(export.ExportError, match="not an Iceberg table"):
        export.require_writable_target(str(tmp_path), overwrite=True)


def test_the_copy_reads_the_layer_and_writes_v3():
    sql = export.copy_iceberg_sql("/tmp/in.gpkg", "roads", "/tmp/out", "zstd")
    assert "ST_Read('/tmp/in.gpkg', layer='roads')" in sql
    assert "TO '/tmp/out'" in sql
    assert '"format-version" 3' in sql
    assert "\"write.parquet.compression-codec\" 'zstd'" in sql


def test_snappy_leaves_the_writer_default_alone():
    sql = export.copy_iceberg_sql("/tmp/in.gpkg", "roads", "/tmp/out", "snappy")
    assert "compression-codec" not in sql


def test_an_unknown_codec_refuses():
    with pytest.raises(export.ExportError, match="codec"):
        export.copy_iceberg_sql("/tmp/in.gpkg", "roads", "/tmp/out", "brotli-ish")


def test_hostile_paths_stay_quoted():
    sql = export.copy_iceberg_sql("/tmp/o'brien.gpkg", "ro'ads", "/tmp/out", "zstd")
    assert "o''brien" in sql
    assert "ro''ads" in sql


def test_a_missing_metadata_document_is_an_error(tmp_path):
    with pytest.raises(export.ExportError, match="did not finish"):
        export.written_metadata_path(str(tmp_path))


def test_the_latest_metadata_document_wins(tmp_path):
    folder = tmp_path / "metadata"
    folder.mkdir()
    (folder / "00001-a.metadata.json").write_text("{}")
    (folder / "00002-b.metadata.json").write_text("{}")
    assert export.written_metadata_path(str(tmp_path)).name == "00002-b.metadata.json"
