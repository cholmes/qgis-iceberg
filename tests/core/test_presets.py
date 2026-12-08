"""The preset model is pure data, so it tests headless."""

from __future__ import annotations

from iceberg_toolkit.core import presets


def test_the_default_tabs_cover_the_testbed_and_the_fixtures():
    tabs = presets.default_tabs()
    names = [tab.name for tab in tabs]
    assert names == ["Testbed", "Versioned", "Test fixtures"]
    for tab in tabs:
        assert tab.presets
        for preset in tab.presets:
            assert preset.url.startswith("https://data.source.coop/")
            assert preset.title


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
