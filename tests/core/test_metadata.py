from __future__ import annotations

import json
from pathlib import Path

import pytest

from iceberg_toolkit.core import metadata
from iceberg_toolkit.core.errors import MetadataError

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def airports() -> metadata.TableMetadata:
    document = json.loads((FIXTURES / "airports-edits-v10.metadata.json").read_text())
    return metadata.parse(document, source_url="https://example.test/v10.metadata.json")


def test_reads_the_document_head(airports):
    assert airports.format_version == 3
    assert airports.location.endswith("tables/airports-edits")
    assert airports.source_url == "https://example.test/v10.metadata.json"


def test_lists_snapshots_in_document_order(airports):
    assert len(airports.snapshots) == 6
    operations = [snap.operation for snap in airports.snapshots]
    assert operations == ["append", "append", "delete", "overwrite", "append", "overwrite"]
    first = airports.snapshots[0]
    assert first.total_records == 970
    assert first.when.year >= 2026
    assert first.manifest_list.startswith(airports.location)


def test_current_snapshot_is_the_head(airports):
    head = airports.current_snapshot
    assert head is not None
    assert head.snapshot_id == airports.current_snapshot_id
    assert head is airports.snapshots[-1]


def test_snapshot_lookup_by_id(airports):
    wanted = airports.snapshots[2]
    assert airports.snapshot(wanted.snapshot_id) is wanted
    with pytest.raises(MetadataError):
        airports.snapshot(1)


def test_finds_the_geometry_column_and_its_crs(airports):
    (geometry,) = airports.geometry_columns
    assert geometry.name == "geometry"
    assert geometry.crs == "OGC:CRS84"
    assert geometry.is_geometry


def test_plain_columns_are_not_geometry(airports):
    plain = next(column for column in airports.columns if column.name == "name")
    assert not plain.is_geometry
    assert plain.crs is None


def test_refs_hold_the_main_branch(airports):
    (main,) = airports.refs
    assert main.name == "main"
    assert main.type == "branch"
    assert main.snapshot_id == airports.current_snapshot_id
    assert airports.tags == ()
    assert airports.tags_of(main.snapshot_id) == ()


def test_rejects_a_document_that_is_not_table_metadata():
    with pytest.raises(MetadataError):
        metadata.parse({"type": "Catalog", "stac_version": "1.1.0"})


def test_rejects_a_document_with_a_missing_schema():
    with pytest.raises(MetadataError):
        metadata.parse(
            {"format-version": 3, "table-uuid": "u", "schemas": [], "current-schema-id": 0}
        )


def test_reads_a_minimal_empty_table():
    table = metadata.parse(
        {
            "format-version": 3,
            "table-uuid": "u",
            "schemas": [
                {
                    "schema-id": 0,
                    "fields": [{"id": 1, "name": "geom", "type": "geometry(EPSG:5070)"}],
                }
            ],
            "current-schema-id": 0,
        }
    )
    assert table.current_snapshot is None
    assert table.snapshots == ()
    (geom,) = table.geometry_columns
    assert geom.crs == "EPSG:5070"


def test_tags_and_identifier_fields_and_schema_variants():
    table = metadata.parse(
        {
            "format-version": 3,
            "table-uuid": "u",
            "schemas": [
                {
                    "schema-id": 1,
                    "identifier-field-ids": [1],
                    "fields": [{"id": 1, "name": "pk", "type": "string", "required": True}],
                }
            ],
            "current-schema-id": 1,
            "current-snapshot-id": 5,
            "snapshots": [
                {"snapshot-id": 5, "timestamp-ms": 1796333453687, "manifest-list": "m.avro"}
            ],
            "refs": {
                "main": {"snapshot-id": 5, "type": "branch"},
                "v1.0": {"snapshot-id": 5, "type": "tag"},
            },
        }
    )
    assert table.identifier_field_ids == (1,)
    assert table.tags_of(5) == ("v1.0",)
    assert table.snapshots[0].operation == ""
    assert table.snapshots[0].total_records is None


def test_rejects_a_schema_id_the_document_does_not_hold():
    with pytest.raises(MetadataError):
        metadata.parse(
            {
                "format-version": 3,
                "table-uuid": "u",
                "schemas": [{"schema-id": 0, "fields": []}],
                "current-schema-id": 7,
            }
        )


def test_reads_a_format_version_1_single_schema():
    table = metadata.parse(
        {
            "format-version": 1,
            "table-uuid": "u",
            "schema": {"fields": [{"id": 1, "name": "a", "type": "string"}]},
        }
    )
    assert table.columns[0].name == "a"


def test_falls_back_to_the_last_schema_when_no_current_id_is_named():
    table = metadata.parse(
        {
            "format-version": 2,
            "table-uuid": "u",
            "schemas": [
                {"schema-id": 0, "fields": []},
                {"schema-id": 1, "fields": [{"id": 1, "name": "b", "type": "string"}]},
            ],
        }
    )
    assert table.columns[0].name == "b"


def test_columns_at_returns_the_snapshot_schema(airports):
    first = airports.snapshots[0]
    names_then = {column.name for column in airports.columns_at(first.snapshot_id)}
    names_now = {column.name for column in airports.columns}
    assert "review_note" in names_now
    assert "review_note" not in names_then
    last = airports.snapshots[-1]
    assert airports.columns_at(last.snapshot_id) == airports.columns


def test_columns_at_falls_back_to_the_current_columns(airports):
    assert airports.columns_at(999) == airports.columns


# -- row counts, free of any scan ----------------------------------------


def _snapshot(**summary):
    return metadata.Snapshot(
        snapshot_id=1, timestamp_ms=0, manifest_list="x", summary=dict(summary)
    )


def test_an_append_only_snapshot_reports_its_records_as_live():
    assert _snapshot(**{"total-records": "87"}).live_records == 87


def test_delete_files_come_off_the_live_count():
    # Measured against the testbed: airports-edits reports 3006 records and
    # 716 position deletes, and a count(*) over it returns 2290.
    snapshot = _snapshot(
        **{"total-records": "3006", "total-position-deletes": "716"},
    )
    assert snapshot.live_records == 2290


def test_equality_deletes_count_too():
    snapshot = _snapshot(
        **{
            "total-records": "100",
            "total-position-deletes": "10",
            "total-equality-deletes": "5",
        }
    )
    assert snapshot.live_records == 85


def test_a_snapshot_without_a_record_count_reports_none():
    assert _snapshot(operation="append").live_records is None


def test_nonsense_delete_counters_do_not_crash_the_count():
    assert _snapshot(**{"total-records": "10", "total-position-deletes": "???"}).live_records == 10


def test_deletes_can_never_push_the_count_below_zero():
    assert _snapshot(**{"total-records": "10", "total-position-deletes": "99"}).live_records == 0


def test_a_negative_current_snapshot_id_means_an_empty_table():
    # Writers in the wild use -1 for "no current snapshot" where the spec
    # just leaves the key out. Both describe an empty table.
    document = {
        "format-version": 3,
        "table-uuid": "u",
        "location": "s3://b/t",
        "current-snapshot-id": -1,
        "schemas": [{"schema-id": 0, "type": "struct", "fields": []}],
        "current-schema-id": 0,
        "snapshots": [],
    }
    table = metadata.parse(document)
    assert table.current_snapshot is None
    assert table.row_count == 0
