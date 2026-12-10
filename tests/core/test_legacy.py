"""Reading the two settings shapes earlier versions wrote."""

from __future__ import annotations

import json

import pytest

from iceberg_toolkit.core import connections, legacy

OLD_CATALOGS = json.dumps(
    [
        {"name": "Prod", "uri": "https://x/iceberg", "warehouse": "wh", "token": "t"},
        {"uri": "https://y/iceberg"},
    ]
)

OLD_PRESETS = json.dumps(
    [
        {
            "name": "Hydrography (NHDPlus HR)",
            "presets": [
                {"title": "NHD Flowline", "url": "https://x/flowline.json", "rows": 7},
                {"title": "NHD Area", "url": "https://x/area.json"},
            ],
        },
        {"name": "Empty", "presets": []},
    ]
)


def test_old_catalogs_become_rest_connections():
    found = legacy.catalogs(OLD_CATALOGS)
    assert [c.name for c in found] == ["Prod", "https://y/iceberg"]
    assert all(c.kind == connections.KIND_REST for c in found)
    assert found[0].warehouse == "wh"
    assert found[0].token == "t"


def test_old_presets_become_tables_to_register():
    found = legacy.preset_tables(OLD_PRESETS)
    assert len(found) == 2
    # The tab name was the group, so it becomes the namespace - usable as
    # a path segment, which the name the user typed was not.
    assert {table.namespace for table in found} == {"hydrography_nhdplus_hr"}
    assert [table.title for table in found] == ["nhd_flowline", "nhd_area"]
    assert found[0].url == "https://x/flowline.json"


def test_a_preset_tab_holding_nothing_contributes_nothing():
    assert legacy.preset_tables(json.dumps([{"name": "Empty", "presets": []}])) == ()


@pytest.mark.parametrize("text", ["", "not json", "null", "{}", "[1, 2]"])
def test_a_payload_that_is_not_a_list_of_records_yields_nothing(text):
    assert legacy.catalogs(text) == ()
    assert legacy.preset_tables(text) == ()


def test_damaged_entries_are_dropped_and_the_rest_survive():
    text = json.dumps([{"name": "no uri"}, {"uri": "https://ok"}])
    assert [c.uri for c in legacy.catalogs(text)] == ["https://ok"]
    text = json.dumps(
        [
            {"presets": [{"url": "https://orphan"}]},
            {"name": "Good", "presets": "not a list"},
            {"name": "Good", "presets": [{"title": "T"}, {"url": "https://keep"}]},
        ]
    )
    # A tab with no name has nowhere to go; a preset with no URL is not a
    # table. What remains is the one entry that names both.
    assert [table.url for table in legacy.preset_tables(text)] == ["https://keep"]


def test_a_preset_with_no_title_falls_back_to_its_url():
    text = json.dumps([{"name": "G", "presets": [{"url": "https://x/a.json"}]}])
    assert legacy.preset_tables(text)[0].title == "https_x_a_json"
