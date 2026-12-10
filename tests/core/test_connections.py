"""The connection record, its settings round-trip, and its exchange file."""

from __future__ import annotations

import pytest

from iceberg_toolkit.core import connections


def test_a_fresh_install_starts_with_the_public_test_catalogs():
    seeded = connections.seeded()
    assert [connection.name for connection in seeded] == [
        "Iceberg Testbed",
        "Test Fixtures",
    ]
    assert all(connection.is_static for connection in seeded)
    # Seeded catalogs are someone else's: nothing may be written to them.
    assert not any(connection.writable for connection in seeded)


def test_only_a_static_catalog_the_user_owns_is_writable():
    owned_static = connections.Connection(
        name="Mine", kind=connections.KIND_STATIC, uri="/tmp/cat", owned=True
    )
    owned_rest = connections.Connection(
        name="Service", kind=connections.KIND_REST, uri="https://x", owned=True
    )
    assert owned_static.writable
    # A REST service is never ours to write by pointing settings at it.
    assert not owned_rest.writable


def test_a_table_identifier_joins_its_namespace_levels():
    assert connections.identifier(("a", "b"), "t") == "a.b.t"
    assert connections.identifier((), "t") == "t"


def test_hiding_a_table_is_idempotent_and_reversible():
    start = connections.Connection(name="C")
    hidden = connections.hide(start, "ns.t")
    assert hidden.hidden == ("ns.t",)
    assert hidden.hides("ns.t")
    # Hiding twice must not accumulate duplicates.
    assert connections.hide(hidden, "ns.t") is hidden
    assert connections.unhide(hidden, "ns.t").hidden == ()
    # Unhiding something never hidden is harmless.
    assert connections.unhide(start, "ns.t").hidden == ()


def test_connections_round_trip_through_settings_text():
    original = (
        connections.Connection(
            name="Warehouse",
            kind=connections.KIND_REST,
            uri="https://catalog.example.com",
            warehouse="wh",
            token="secret",
        ),
        connections.Connection(
            name="My Catalog",
            kind=connections.KIND_STATIC,
            uri="/home/me/catalog",
            owned=True,
            hidden=("ns.old",),
        ),
    )
    assert connections.from_text(connections.to_text(original)) == original


@pytest.mark.parametrize("text", ["", "not json", "null", '{"a": 1}', "[1, 2]"])
def test_broken_settings_text_heals_to_nothing(text):
    assert connections.from_text(text) == ()


def test_a_damaged_entry_is_dropped_and_the_rest_survive():
    text = (
        '[{"uri": "https://a"},'
        ' {"name": "", "uri": ""},'
        ' {"name": "B", "uri": "https://b", "kind": "nonsense"}]'
    )
    found = connections.from_text(text)
    # The first entry has no name, so its URI becomes one.
    assert [connection.name for connection in found] == ["https://a", "B"]
    # An unknown kind falls back rather than failing the whole read.
    assert found[1].kind == connections.KIND_REST


def test_a_hidden_list_of_the_wrong_shape_is_ignored():
    text = '[{"name": "A", "uri": "u", "hidden": "ns.t"}]'
    assert connections.from_text(text)[0].hidden == ()
    text = '[{"name": "A", "uri": "u", "hidden": ["ok", 7, ""]}]'
    assert connections.from_text(text)[0].hidden == ("ok",)


# -- the exchange file ---------------------------------------------------

SHARED = (
    connections.Connection(
        name="Warehouse",
        kind=connections.KIND_REST,
        uri="https://catalog.example.com",
        warehouse="wh",
        token="s3cr3t",
    ),
)


def test_an_export_withholds_the_token_by_default():
    text = connections.to_exchange_xml(SHARED)
    # The point of the default: an exchange file is made to be handed on.
    assert "s3cr3t" not in text
    assert connections.from_exchange_xml(text)[0].token == ""


def test_an_export_carries_the_token_when_asked():
    text = connections.to_exchange_xml(SHARED, with_credentials=True)
    assert connections.from_exchange_xml(text)[0].token == "s3cr3t"


def test_an_export_keeps_what_travels_and_drops_what_does_not():
    local = connections.Connection(
        name="My Catalog",
        kind=connections.KIND_STATIC,
        uri="/home/me/catalog",
        owned=True,
        hidden=("ns.t",),
    )
    loaded = connections.from_exchange_xml(connections.to_exchange_xml((local,)))[0]
    assert (loaded.name, loaded.kind, loaded.uri) == (
        "My Catalog",
        connections.KIND_STATIC,
        "/home/me/catalog",
    )
    # One machine's ownership and one person's hidden tables do not travel.
    assert not loaded.owned
    assert loaded.hidden == ()


def test_an_export_omits_an_empty_warehouse():
    bare = connections.Connection(name="A", uri="https://a")
    assert "warehouse" not in connections.to_exchange_xml((bare,))


def test_another_providers_exchange_file_is_refused():
    text = '<qgsPgConnections version="1.0"><postgis name="x"/></qgsPgConnections>'
    with pytest.raises(connections.ExchangeError):
        connections.from_exchange_xml(text)


def test_text_that_is_not_xml_is_refused():
    with pytest.raises(connections.ExchangeError):
        connections.from_exchange_xml("not xml at all")


def test_an_exchange_file_records_its_version():
    assert connections.EXCHANGE_VERSION in connections.to_exchange_xml(SHARED)


@pytest.mark.parametrize(
    "text",
    [
        '<!DOCTYPE x [<!ENTITY a "boom">]><qgsIcebergConnections/>',
        "<!doctype x><qgsIcebergConnections/>",
        "",
        "   ",
    ],
)
def test_a_file_that_could_expand_or_holds_nothing_is_refused(text):
    # An exchange file is untrusted input: it came from wherever the user
    # got it. Entity declarations are what billion-laughs and external
    # entity reads need, and no connections file needs them.
    with pytest.raises(connections.ExchangeError):
        connections.from_exchange_xml(text)


def test_a_billion_laughs_payload_never_reaches_the_parser():
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
        '<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>'
        "<qgsIcebergConnections><iceberg name='&lol2;'/></qgsIcebergConnections>"
    )
    with pytest.raises(connections.ExchangeError, match="doctype"):
        connections.from_exchange_xml(bomb)
