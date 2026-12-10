"""The static catalog layout: the paths and the documents at them.

The layout is not ours to invent - the public iceberg-testbed already
publishes a catalog this way, and ``restcat``'s parsers read it. These
tests pin the paths and shapes so a local catalog stays readable by the
same code that reads the remote one.
"""

from __future__ import annotations

import pytest

from iceberg_toolkit.core import localcat, restcat


def test_the_paths_mirror_the_rest_endpoints():
    assert localcat.config_path() == "v1/config"
    assert localcat.namespaces_path() == "v1/namespaces"
    assert localcat.namespaces_path(("a",)) == "v1/namespaces/a"
    assert localcat.namespace_path(("a",)) == "v1/namespaces/a"
    assert localcat.tables_path(("a",)) == "v1/namespaces/a/tables"
    assert localcat.table_path(("a",), "t") == "v1/namespaces/a/tables/t"


def test_a_nested_namespace_joins_on_the_unit_separator():
    # The same join the protocol puts in a URL, so one reader serves both.
    path = localcat.tables_path(("a", "b"))
    assert path == f"v1/namespaces/a{restcat.SEPARATOR}b/tables"


@pytest.mark.parametrize(
    "call",
    [
        lambda: localcat.namespace_path(()),
        lambda: localcat.tables_path(()),
        lambda: localcat.table_path((), "t"),
        lambda: localcat.table_path(("a",), ""),
    ],
)
def test_a_path_with_nothing_to_name_is_refused(call):
    with pytest.raises(localcat.LocalCatalogError):
        call()


def test_the_config_names_only_the_endpoints_a_file_tree_can_serve():
    config = localcat.config_doc()
    # No prefix: a tree of files has nothing to route.
    assert restcat.prefix_of(config) == ""
    assert all("GET" in endpoint for endpoint in config["endpoints"])
    assert not any("POST" in endpoint for endpoint in config["endpoints"])


def test_the_namespace_list_reads_back_through_restcat():
    namespaces = (("a",), ("b", "c"))
    document = localcat.namespaces_doc(namespaces)
    assert restcat.parse_namespaces(document) == namespaces


def test_the_table_list_reads_back_through_restcat():
    document = localcat.tables_doc(("ns",), ("one", "two"))
    parsed = restcat.parse_tables(document)
    assert [table.name for table in parsed] == ["one", "two"]
    assert all(table.namespace == ("ns",) for table in parsed)


def test_a_namespace_record_carries_its_properties():
    document = localcat.namespace_doc(("a", "b"), {"owner": "me"})
    assert document == {"namespace": ["a", "b"], "properties": {"owner": "me"}}
    assert localcat.namespace_doc(("a",))["properties"] == {}


def test_a_table_pointer_names_where_the_metadata_lives():
    document = localcat.table_doc("https://host/t/metadata/v1.metadata.json")
    assert localcat.pointer_location(document) == "https://host/t/metadata/v1.metadata.json"


def test_a_pointer_records_whether_the_table_is_only_referenced():
    # Borrowed tables stay marked: committing through a pointer we do not
    # own would fork the table from its real catalog.
    assert localcat.is_reference(localcat.table_doc("https://host/m.json"))
    owned = localcat.table_doc("https://host/m.json", reference=False)
    assert not localcat.is_reference(owned)
    assert "iceberg-toolkit-reference" not in owned


def test_a_pointer_with_no_location_is_refused_on_both_sides():
    with pytest.raises(localcat.LocalCatalogError):
        localcat.table_doc("")
    with pytest.raises(localcat.LocalCatalogError):
        localcat.pointer_location({})


def test_a_list_can_be_read_back_for_editing_in_place():
    document = localcat.tables_doc(("ns",), ("one", "two"))
    assert localcat.names_of(document) == ("one", "two")
    document = localcat.namespaces_doc((("a",), ("b", "c")))
    assert localcat.namespaces_of(document) == (("a",), ("b", "c"))


@pytest.mark.parametrize("document", [{}, {"identifiers": "no"}, {"namespaces": 7}])
def test_reading_back_a_damaged_list_yields_nothing(document):
    assert localcat.names_of(document) == ()
    assert localcat.namespaces_of(document) == ()


def test_reading_back_skips_entries_that_name_nothing():
    document = {"identifiers": [{"name": "ok"}, {}, {"name": ""}, "junk"]}
    assert localcat.names_of(document) == ("ok",)
    document = {"namespaces": [["a"], [], "junk"]}
    assert localcat.namespaces_of(document) == (("a",),)


# -- names that have to survive as path segments -------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hydrography (NHDPlus HR)", "hydrography_nhdplus_hr"),
        ("nhd_flowline", "nhd_flowline"),
        ("  spaced  out  ", "spaced_out"),
        ("Already-Fine_1", "already-fine_1"),
        ("...", "unnamed"),
        ("", "unnamed"),
    ],
)
def test_a_name_reduces_to_something_usable_as_a_file_name(text, expected):
    assert localcat.safe_segment(text) == expected


def test_names_differing_only_in_case_cannot_collide():
    # A case-insensitive filesystem would make these one file, so they
    # must already be one name before anything is written.
    assert localcat.safe_segment("Roads") == localcat.safe_segment("roads")
