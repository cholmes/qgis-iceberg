"""Walking a static catalog: the REST layout, and a STAC tree.

A local static catalog needs no network and no QGIS to read, so the walk
tests headless against a temp directory. That is the point of the
layout: the same parsers serve a folder and a service.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from iceberg_toolkit.core import connections, localcat, metadata
from iceberg_toolkit.qgis_io import catalog_source, network

if TYPE_CHECKING:
    from pathlib import Path

TABLE = {
    "format-version": 3,
    "table-uuid": "416e1efa-ab62-406d-b9da-efd26d6fe7b7",
    "location": "https://host/roads/table",
    "current-snapshot-id": -1,
    "schemas": [
        {
            "schema-id": 0,
            "type": "struct",
            "fields": [
                {"id": 1, "name": "name", "type": "string", "required": False},
                {
                    "id": 2,
                    "name": "geom",
                    "type": "geometry(OGC:CRS84)",
                    "required": False,
                },
            ],
        }
    ],
    "current-schema-id": 0,
    "snapshots": [],
}


def write(root: Path, relative: str, document: dict) -> None:
    """Write one document where a local catalog keeps it.

    Suffixed, because on a filesystem ``v1/namespaces`` cannot be both
    the list and the directory holding each namespace.
    """
    path = root / localcat.local_path(relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


@pytest.fixture
def rest_catalog(tmp_path: Path) -> Path:
    """A static catalog in the REST layout, with one nested namespace."""
    root = tmp_path / "catalog"
    write(root, localcat.config_path(), localcat.config_doc())
    write(root, localcat.namespaces_path(), localcat.namespaces_doc((("roads",),)))
    write(root, localcat.namespace_path(("roads",)), localcat.namespace_doc(("roads",)))
    write(root, localcat.tables_path(("roads",)), localcat.tables_doc(("roads",), ("main",)))
    metadata_file = root / "roads-main.metadata.json"
    metadata_file.write_text(json.dumps(TABLE), encoding="utf-8")
    write(
        root,
        localcat.table_path(("roads",), "main"),
        localcat.table_doc(str(metadata_file)),
    )
    return root


def connection_for(root: Path) -> connections.Connection:
    return connections.Connection(
        name="Local", kind=connections.KIND_STATIC, uri=str(root), owned=True
    )


def test_a_folder_of_files_walks_like_a_catalog(rest_catalog: Path):
    source = catalog_source.source_for(connection_for(rest_catalog))
    assert isinstance(source, catalog_source.StaticSource)
    assert source.is_local
    assert not source.stac()
    assert source.namespaces() == (("roads",),)
    tables = source.tables(("roads",))
    assert [table.name for table in tables] == ["main"]


def test_a_table_pointer_is_followed_to_its_metadata(rest_catalog: Path):
    source = catalog_source.source_for(connection_for(rest_catalog))
    table = source.tables(("roads",))[0]
    loaded = source.load(table)
    assert isinstance(loaded, metadata.TableMetadata)
    assert loaded.table_uuid == TABLE["table-uuid"]
    # The geometry column and its CRS survive the hop, because that is
    # what every caller downstream needs.
    assert [column.name for column in loaded.geometry_columns] == ["geom"]
    assert loaded.geometry_columns[0].crs == "OGC:CRS84"


def test_an_embedded_metadata_document_is_used_as_is(tmp_path: Path):
    # A service answers with the metadata inline; a static catalog may
    # too. Both have to read.
    root = tmp_path / "catalog"
    write(root, localcat.config_path(), localcat.config_doc())
    write(root, localcat.namespaces_path(), localcat.namespaces_doc((("ns",),)))
    write(root, localcat.tables_path(("ns",)), localcat.tables_doc(("ns",), ("t",)))
    write(
        root,
        localcat.table_path(("ns",), "t"),
        {"metadata-location": "https://host/m.json", "metadata": TABLE},
    )
    source = catalog_source.source_for(connection_for(root))
    loaded = source.load(source.tables(("ns",))[0])
    assert loaded.source_url == "https://host/m.json"


def test_a_missing_document_reads_as_a_fetch_failure(tmp_path: Path):
    root = tmp_path / "nothing"
    root.mkdir()
    write(root, localcat.config_path(), localcat.config_doc())
    source = catalog_source.source_for(connection_for(root))
    with pytest.raises(network.FetchError):
        source.namespaces()


def test_a_nested_listing_drops_the_parent_it_repeats(tmp_path: Path):
    root = tmp_path / "catalog"
    write(root, localcat.config_path(), localcat.config_doc())
    # Some catalogs echo the parent back in its own child listing.
    write(
        root,
        localcat.namespaces_path(("a",)),
        localcat.namespaces_doc((("a",), ("a", "b"))),
    )
    source = catalog_source.source_for(connection_for(root))
    assert source.namespaces(("a",)) == (("a", "b"),)


# -- the STAC tree -------------------------------------------------------


@pytest.fixture
def stac_catalog(tmp_path: Path) -> Path:
    """A STAC catalog with one child catalog holding one collection."""
    root = tmp_path / "stac"
    root.mkdir()
    metadata_file = root / "roads.metadata.json"
    metadata_file.write_text(json.dumps(TABLE), encoding="utf-8")
    (root / "collection.json").write_text(
        json.dumps(
            {
                "type": "Collection",
                "id": "roads",
                "title": "Roads",
                "iceberg:metadata_location": str(metadata_file),
                "table:row_count": 7,
            }
        ),
        encoding="utf-8",
    )
    (root / "group.json").write_text(
        json.dumps(
            {
                "type": "Catalog",
                "id": "group",
                "links": [
                    {"rel": "child", "href": str(root / "collection.json"), "title": "roads"}
                ],
            }
        ),
        encoding="utf-8",
    )
    (root / "catalog.json").write_text(
        json.dumps(
            {
                "type": "Catalog",
                "id": "root",
                "links": [{"rel": "child", "href": str(root / "group.json"), "title": "group"}],
            }
        ),
        encoding="utf-8",
    )
    return root


def test_a_stac_catalog_walks_as_namespaces_and_tables(stac_catalog: Path):
    source = catalog_source.source_for(connection_for(stac_catalog))
    # No v1/config, so the walk falls to STAC rather than failing.
    assert source.stac()
    assert source.namespaces() == (("group",),)
    tables = source.tables(("group",))
    assert [table.name for table in tables] == ["roads"]


def test_a_stac_collection_resolves_to_its_iceberg_table(stac_catalog: Path):
    source = catalog_source.source_for(connection_for(stac_catalog))
    table = source.tables(("group",))[0]
    assert source.load(table).table_uuid == TABLE["table-uuid"]


def test_a_stac_level_holding_no_collections_has_no_tables(stac_catalog: Path):
    source = catalog_source.source_for(connection_for(stac_catalog))
    assert source.tables(()) == ()


def test_a_rest_connection_gets_the_rest_source():
    connection = connections.Connection(
        name="Remote", kind=connections.KIND_REST, uri="https://host/iceberg"
    )
    assert isinstance(catalog_source.source_for(connection), catalog_source.RestSource)


def test_an_unsuffixed_tree_reads_too(tmp_path: Path):
    # A catalog mirrored from object storage has no suffixes, because
    # there a key may be both a document and a prefix. Only the parts
    # that do not collide can exist on a filesystem, but those must read.
    root = tmp_path / "mirror"
    (root / "v1").mkdir(parents=True)
    (root / "v1" / "config").write_text(json.dumps(localcat.config_doc()), encoding="utf-8")
    (root / "v1" / "namespaces").write_text(
        json.dumps(localcat.namespaces_doc((("roads",),))), encoding="utf-8"
    )
    source = catalog_source.source_for(connection_for(root))
    assert not source.stac()
    assert source.namespaces() == (("roads",),)


# -- what the Add Iceberg Data list shows --------------------------------
#
# read_level is the Browse tab's whole reading step, kept out of the Qt
# class so it tests here rather than only by hand in QGIS.


def test_a_level_read_carries_the_counts_and_geometry(rest_catalog: Path):
    from iceberg_toolkit.qgis_io.catalog_source import read_level

    source = catalog_source.source_for(connection_for(rest_catalog))
    top = read_level(source, ())
    assert top.namespaces == (("roads",),)
    # Nothing is listed as a table at the top level, only namespaces.
    assert top.tables == ()
    inside = read_level(source, ("roads",))
    assert [table.name for table in inside.tables] == ["main"]
    detail = inside.details["main"]
    assert detail.geometry == "geom"
    assert detail.crs == "OGC:CRS84"


def test_a_level_read_survives_a_catalog_that_refuses_nested_listing(tmp_path: Path):
    from iceberg_toolkit.qgis_io.catalog_source import read_level

    root = tmp_path / "catalog"
    write(root, localcat.config_path(), localcat.config_doc())
    write(root, localcat.tables_path(("ns",)), localcat.tables_doc(("ns",), ("t",)))
    # No namespaces document at all: plenty of catalogs reject that call
    # while still holding tables, and the tables are the point.
    source = catalog_source.source_for(connection_for(root))
    level = read_level(source, ("ns",))
    assert level.namespaces == ()
    assert [table.name for table in level.tables] == ["t"]


def test_a_table_that_will_not_load_is_still_listed(tmp_path: Path):
    from iceberg_toolkit.qgis_io.catalog_source import read_level

    root = tmp_path / "catalog"
    write(root, localcat.config_path(), localcat.config_doc())
    write(root, localcat.tables_path(("ns",)), localcat.tables_doc(("ns",), ("broken",)))
    write(root, localcat.table_path(("ns",), "broken"), localcat.table_doc("/nowhere.json"))
    level = read_level(catalog_source.source_for(connection_for(root)), ("ns",))
    # Listed, just without the numbers - a table you cannot read is still
    # worth seeing, so you know it is there.
    assert [table.name for table in level.tables] == ["broken"]
    assert "broken" not in level.details
