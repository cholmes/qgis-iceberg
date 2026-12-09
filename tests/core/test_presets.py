"""The preset model is pure data, so it tests headless."""

from __future__ import annotations

from iceberg_toolkit.core import presets


def test_the_default_tabs_mirror_the_testbed_groups():
    tabs = presets.default_tabs()
    names = [tab.name for tab in tabs]
    assert names == ["Testbed", "Hydrography (NHDPlus HR)", "Test fixtures"]
    for tab in tabs:
        assert tab.presets
        for preset in tab.presets:
            assert preset.url.startswith("https://data.source.coop/")
            assert preset.title


def test_the_default_preset_urls_are_unique():
    urls = [preset.url for tab in presets.default_tabs() for preset in tab.presets]
    assert len(urls) == len(set(urls))


def test_the_testbed_presets_point_at_the_current_group_layout():
    by_name = {tab.name: tab for tab in presets.default_tabs()}
    base = "https://data.source.coop/portolan-mirrors/iceberg-testbed/"
    assert len(by_name["Testbed"].presets) == 13
    assert all(p.url.startswith(base + "standalone/") for p in by_name["Testbed"].presets)
    hydro = by_name["Hydrography (NHDPlus HR)"].presets
    assert len(hydro) == 15
    assert all(p.url.startswith(base + "hydrography/") for p in hydro)


def test_tabs_round_trip_through_json():
    tabs = presets.default_tabs()
    assert presets.tabs_from_text(presets.tabs_to_text(tabs)) == tabs


def test_a_preset_without_a_row_count_round_trips():
    tabs = (presets.PresetTab("Mine", (presets.Preset("t", "https://x/metadata.json"),)),)
    assert presets.tabs_from_text(presets.tabs_to_text(tabs)) == tabs


def test_broken_stored_json_reads_as_empty():
    assert presets.tabs_from_text("") == ()
    assert presets.tabs_from_text("not json") == ()
    assert presets.tabs_from_text('{"name": "a dict, not a list"}') == ()


def test_damaged_entries_are_dropped_not_fatal():
    text = (
        '[{"name": "ok", "presets": [{"title": "", "url": "https://x"},'
        ' {"title": "no url"}, "not a dict"]},'
        ' {"presets": []}, {"name": "", "presets": []}]'
    )
    tabs = presets.tabs_from_text(text)
    assert len(tabs) == 1
    assert tabs[0].name == "ok"
    # A missing title falls back to the URL; entries without a URL vanish.
    assert tabs[0].presets == (presets.Preset("https://x", "https://x"),)
