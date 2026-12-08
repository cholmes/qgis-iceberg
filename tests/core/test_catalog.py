from __future__ import annotations

import json
from pathlib import Path

from iceberg_toolkit.core import catalog

FIXTURES = Path(__file__).parent / "fixtures"
BASE = "https://example.test/testbed/"


def test_classifies_table_metadata():
    document = json.loads((FIXTURES / "airports-edits-v10.metadata.json").read_text())
    got = catalog.classify(document, BASE + "tables/a/metadata/v10.metadata.json")
    assert got.kind == "table"
    assert got.table is not None
    assert got.table.metadata_url.endswith("v10.metadata.json")
    assert got.table.title == "airports-edits"


def test_classifies_a_collection_with_iceberg_location():
    document = {
        "type": "Collection",
        "id": "ch-aerodromes",
        "title": "Swiss aerodromes",
        "description": "FOCA aerodromes",
        "table:row_count": 87,
        "iceberg:metadata_location": "https://example.test/tables/ch/metadata/x.metadata.json",
        "links": [],
    }
    got = catalog.classify(document, BASE + "ch/collection.json")
    assert got.kind == "collection"
    assert got.table is not None
    assert got.table.metadata_url == "https://example.test/tables/ch/metadata/x.metadata.json"
    assert got.table.title == "Swiss aerodromes"
    assert got.table.row_count == 87


def test_collection_falls_back_to_the_iceberg_asset():
    document = {
        "type": "Collection",
        "id": "t",
        "assets": {
            "iceberg": {
                "href": "../tables/t/metadata/y.metadata.json",
                "type": "application/vnd.apache.iceberg+json",
            },
            "thumbnail": {"href": "thumb.png", "type": "image/png"},
        },
    }
    got = catalog.classify(document, BASE + "t/collection.json")
    assert got.table is not None
    assert got.table.metadata_url == BASE + "tables/t/metadata/y.metadata.json"


def test_collection_without_iceberg_has_no_table():
    got = catalog.classify({"type": "Collection", "id": "plain"}, BASE)
    assert got.kind == "collection"
    assert got.table is None


def test_classifies_a_catalog_and_resolves_children():
    document = {
        "type": "Catalog",
        "id": "root",
        "links": [
            {"rel": "child", "href": "./single-snapshot/catalog.json", "title": "Single"},
            {"rel": "child", "href": "https://other.test/c.json"},
            {"rel": "self", "href": "./catalog.json"},
        ],
    }
    got = catalog.classify(document, BASE + "catalog.json")
    assert got.kind == "catalog"
    assert [c.url for c in got.children] == [
        BASE + "single-snapshot/catalog.json",
        "https://other.test/c.json",
    ]
    assert got.children[0].title == "Single"
    assert got.children[1].title == "https://other.test/c.json"


def test_other_documents_classify_as_other():
    assert catalog.classify({"hello": "world"}, BASE).kind == "other"
    assert catalog.classify({"type": "Feature"}, BASE).kind == "other"


def test_bad_row_count_is_dropped():
    document = {
        "type": "Collection",
        "id": "t",
        "table:row_count": "many",
        "iceberg:metadata_location": "x.metadata.json",
    }
    got = catalog.classify(document, BASE)
    assert got.table is not None
    assert got.table.row_count is None


def test_dropped_links_are_recognized():
    assert catalog.looks_like_table_link("https://x/t/metadata/v3.metadata.json")
    assert catalog.looks_like_table_link("https://x/t/collection.json?sig=abc")
    assert catalog.looks_like_table_link("/tmp/table/metadata/00001-a.metadata.json")
    assert catalog.looks_like_table_link("https://x/cat/catalog.json")
    assert not catalog.looks_like_table_link("https://x/readme.html")
    assert not catalog.looks_like_table_link("https://x/data.parquet")
    assert not catalog.looks_like_table_link("")
