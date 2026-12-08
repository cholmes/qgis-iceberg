"""The REST catalog half that never fetches: URLs and parsers."""

from __future__ import annotations

import pytest

from iceberg_toolkit.core import restcat


def test_a_pasted_uri_normalizes():
    assert restcat.normalized_base("https://x.example/iceberg/") == "https://x.example/iceberg"
    assert restcat.normalized_base("https://x.example/iceberg/v1") == "https://x.example/iceberg"
    assert restcat.normalized_base("  https://x.example ") == "https://x.example"


def test_the_config_url_carries_the_warehouse():
    assert restcat.config_url("https://x", "") == "https://x/v1/config"
    assert restcat.config_url("https://x", "my wh") == "https://x/v1/config?warehouse=my%20wh"


def test_the_prefix_comes_from_overrides_before_defaults():
    assert (
        restcat.prefix_of({"overrides": {"prefix": "cat1"}, "defaults": {"prefix": "d"}}) == "cat1"
    )
    assert restcat.prefix_of({"defaults": {"prefix": "d"}}) == "d"
    assert restcat.prefix_of({}) == ""


def test_paths_slot_the_prefix_in():
    assert restcat.namespaces_url("https://x", "") == "https://x/v1/namespaces"
    assert restcat.namespaces_url("https://x", "cat1") == "https://x/v1/cat1/namespaces"


def test_nested_namespaces_join_on_the_unit_separator():
    url = restcat.namespaces_url("https://x", "", ("a", "b"))
    assert url == "https://x/v1/namespaces?parent=a%1Fb"
    tables = restcat.tables_url("https://x", "", ("a", "b"))
    assert tables == "https://x/v1/namespaces/a%1Fb/tables"


def test_a_table_url_quotes_the_name():
    table = restcat.TableName(("geo",), "my table")
    assert (
        restcat.table_url("https://x", "", table) == "https://x/v1/namespaces/geo/tables/my%20table"
    )


def test_namespace_answers_parse():
    document = {"namespaces": [["a"], ["a", "b"], [], "junk"]}
    assert restcat.parse_namespaces(document) == (("a",), ("a", "b"))
    with pytest.raises(restcat.RestCatalogError, match="namespaces"):
        restcat.parse_namespaces({})


def test_table_answers_parse():
    document = {"identifiers": [{"namespace": ["geo"], "name": "roads"}, {"name": ""}, "junk"]}
    assert restcat.parse_tables(document) == (restcat.TableName(("geo",), "roads"),)
    with pytest.raises(restcat.RestCatalogError, match="identifiers"):
        restcat.parse_tables({})


def test_a_load_table_answer_yields_metadata_and_location():
    metadata, location = restcat.loaded_metadata(
        {"metadata": {"format-version": 3}, "metadata-location": "s3://b/m.json"}
    )
    assert metadata == {"format-version": 3}
    assert location == "s3://b/m.json"
    with pytest.raises(restcat.RestCatalogError, match="metadata"):
        restcat.loaded_metadata({"metadata-location": "x"})


def test_catalog_entries_round_trip_and_heal():
    entries = (
        restcat.CatalogEntry("prod", "https://x/iceberg", warehouse="wh", token="t"),  # noqa: S106 - a test value, not a secret
        restcat.CatalogEntry("https://y", "https://y"),
    )
    assert restcat.entries_from_text(restcat.entries_to_text(entries)) == entries
    assert restcat.entries_from_text("") == ()
    assert restcat.entries_from_text("not json") == ()
    assert restcat.entries_from_text('[{"name": "no uri"}]') == ()
