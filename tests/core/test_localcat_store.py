"""Writing a local catalog, and reading it back with the real walker.

Every test ends by walking what it wrote through ``catalog_source``,
because a catalog that only its own writer can read is not a catalog.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from iceberg_toolkit.core import connections, localcat, restcat
from iceberg_toolkit.qgis_io import catalog_source, localcat_store

if TYPE_CHECKING:
    from pathlib import Path

LOCATION = "https://host/roads/metadata/v1.metadata.json"


def source_for(root: Path) -> catalog_source.StaticSource:
    connection = connections.Connection(
        name="Mine", kind=connections.KIND_STATIC, uri=str(root), owned=True
    )
    source = catalog_source.source_for(connection)
    assert isinstance(source, catalog_source.StaticSource)
    return source


def test_a_new_catalog_is_walkable_and_empty(tmp_path: Path):
    localcat_store.initialize(tmp_path)
    source = source_for(tmp_path)
    assert not source.stac()
    assert source.namespaces() == ()


def test_initializing_twice_keeps_what_is_there(tmp_path: Path):
    localcat_store.register(tmp_path, ("roads",), "main", LOCATION)
    localcat_store.initialize(tmp_path)
    assert localcat_store.table_names(tmp_path, ("roads",)) == ("main",)


def test_a_registered_table_shows_up_through_the_walker(tmp_path: Path):
    table = localcat_store.register(tmp_path, ("roads",), "Main Roads", LOCATION)
    # The name the user typed becomes a usable file name.
    assert table == restcat.TableName(namespace=("roads",), name="main_roads")
    source = source_for(tmp_path)
    assert source.namespaces() == (("roads",),)
    assert [found.name for found in source.tables(("roads",))] == ["main_roads"]


def test_registering_creates_the_namespace_it_needs(tmp_path: Path):
    localcat_store.register(tmp_path, ("a", "b"), "t", LOCATION)
    assert localcat_store.namespaces(tmp_path) == (("a", "b"),)
    assert source_for(tmp_path).tables(("a", "b"))[0].name == "t"


def test_two_tables_in_one_namespace_both_stay_listed(tmp_path: Path):
    localcat_store.register(tmp_path, ("ns",), "one", LOCATION)
    localcat_store.register(tmp_path, ("ns",), "two", LOCATION)
    assert localcat_store.table_names(tmp_path, ("ns",)) == ("one", "two")


def test_a_duplicate_name_is_refused_rather_than_overwriting(tmp_path: Path):
    localcat_store.register(tmp_path, ("ns",), "one", LOCATION)
    with pytest.raises(localcat_store.StoreError, match="already"):
        localcat_store.register(tmp_path, ("ns",), "one", LOCATION)


def test_names_colliding_after_reduction_are_caught_as_duplicates(tmp_path: Path):
    localcat_store.register(tmp_path, ("ns",), "My Table", LOCATION)
    # "my table" and "My Table" are one file name, so they are one table.
    with pytest.raises(localcat_store.StoreError):
        localcat_store.register(tmp_path, ("ns",), "my table", LOCATION)


def test_a_pointer_records_that_the_table_is_borrowed(tmp_path: Path):
    borrowed = localcat_store.register(tmp_path, ("ns",), "theirs", LOCATION)
    assert localcat_store.is_reference(tmp_path, borrowed)
    ours = localcat_store.register(tmp_path, ("ns",), "ours", LOCATION, reference=False)
    assert not localcat_store.is_reference(tmp_path, ours)


def test_unregistering_removes_the_pointer_and_the_listing(tmp_path: Path):
    table = localcat_store.register(tmp_path, ("ns",), "gone", LOCATION)
    localcat_store.register(tmp_path, ("ns",), "stays", LOCATION)
    localcat_store.unregister(tmp_path, table)
    assert localcat_store.table_names(tmp_path, ("ns",)) == ("stays",)
    assert not (tmp_path / localcat.local_path(localcat.table_path(("ns",), "gone"))).exists()
    # The walker must agree, not just the writer.
    assert [found.name for found in source_for(tmp_path).tables(("ns",))] == ["stays"]


def test_unregistering_something_absent_is_harmless(tmp_path: Path):
    localcat_store.register(tmp_path, ("ns",), "stays", LOCATION)
    localcat_store.unregister(tmp_path, restcat.TableName(("ns",), "never"))
    assert localcat_store.table_names(tmp_path, ("ns",)) == ("stays",)


def test_removing_a_namespace_drops_its_pointers_only(tmp_path: Path):
    localcat_store.register(tmp_path, ("doomed",), "t", LOCATION)
    localcat_store.register(tmp_path, ("kept",), "t", LOCATION)
    localcat_store.remove_namespace(tmp_path, ("doomed",))
    assert localcat_store.namespaces(tmp_path) == (("kept",),)
    assert source_for(tmp_path).namespaces() == (("kept",),)


def test_adding_a_namespace_twice_does_not_duplicate_it(tmp_path: Path):
    localcat_store.add_namespace(tmp_path, ("ns",))
    localcat_store.add_namespace(tmp_path, ("ns",))
    assert localcat_store.namespaces(tmp_path) == (("ns",),)


def test_an_unreadable_document_is_reported_not_ignored(tmp_path: Path):
    localcat_store.initialize(tmp_path)
    path = tmp_path / localcat.local_path(localcat.namespaces_path())
    path.write_text("{ not json", encoding="utf-8")
    with pytest.raises(localcat_store.StoreError, match="unreadable"):
        localcat_store.namespaces(tmp_path)
