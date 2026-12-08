"""The scope save/restore round-trip is pure text, so it tests headless."""

from __future__ import annotations

from iceberg_toolkit.core.query import BBox
from iceberg_toolkit.qgis_io import iceberg_layer

URL = "https://example.com/t/metadata/v3.metadata.json"


def _made(**overrides):
    fields = {
        "gpkg_path": "/scratch/t-abc.gpkg",
        "layer_name": "t",
        "metadata_url": URL,
        "snapshot_id": 123,
        "bbox": BBox(5.0, 45.0, 11.0, 48.0),
        "limit": 1000,
        "srs": "EPSG:4326",
        "title": "My Table",
    }
    fields.update(overrides)
    return iceberg_layer.Materialized(**fields)


def test_scope_round_trips_through_property_text():
    made = _made()
    saved = iceberg_layer.saved_from_text(URL, "123", iceberg_layer.scope_text(made))
    assert saved.metadata_url == URL
    assert saved.snapshot_id == 123
    assert saved.bbox == BBox(5.0, 45.0, 11.0, 48.0)
    assert saved.limit == 1000
    assert saved.srs == "EPSG:4326"
    assert saved.title == "My Table"


def test_scope_round_trips_the_unscoped_head_read():
    made = _made(snapshot_id=None, bbox=None, limit=None, srs=None, title="")
    saved = iceberg_layer.saved_from_text(URL, "", iceberg_layer.scope_text(made))
    assert saved.snapshot_id is None
    assert saved.bbox is None
    assert saved.limit is None
    assert saved.srs is None
    assert saved.title == "t"  # falls back to the layer name


def test_saved_from_text_shrugs_off_old_or_broken_scope_values():
    for scope in ("", "not json", '{"gpkg": "/old/format.gpkg"}', '{"bbox": [1, 2]}', "[1]"):
        saved = iceberg_layer.saved_from_text(URL, "nope", scope)
        assert saved.metadata_url == URL
        assert saved.snapshot_id is None
        assert saved.bbox is None


def test_needs_restore_ignores_layers_without_our_properties():
    class Plain:
        def customProperty(self, key, default=""):  # noqa: N802 - QGIS API name
            return default

    assert not iceberg_layer.needs_restore(Plain())
