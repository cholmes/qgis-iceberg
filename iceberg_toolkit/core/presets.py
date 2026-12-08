"""The preset tables the add dialog offers, and their JSON round-trip.

The dialog shows tabs of named tables; users own every tab (rename,
add, remove, edit entries), and the edited state is stored as JSON in
QgsSettings. This module is the pure part: the dataclasses, the default
tabs seeded from the public iceberg-testbed, and a tolerant parser for
whatever JSON a previous version stored.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

_TESTBED = "https://data.source.coop/portolan-mirrors/iceberg-testbed/"
_FIXTURES = "https://data.source.coop/c-loftus/iceberg-geo-test-fixtures/"


@dataclass(frozen=True)
class Preset:
    """One named table a tab offers."""

    title: str
    url: str
    rows: int | None = None


@dataclass(frozen=True)
class PresetTab:
    """A named tab holding presets."""

    name: str
    presets: tuple[Preset, ...] = ()


def default_tabs() -> tuple[PresetTab, ...]:
    """The tabs a fresh install starts with: the public test tables."""
    single = _TESTBED + "single-snapshot/"
    versioned = _TESTBED + "versioned/"
    return (
        PresetTab(
            "Testbed",
            (
                Preset(
                    "Aerodromes of Switzerland (FOCA)", single + "ch-aerodromes/collection.json", 87
                ),
                Preset(
                    "Country boundaries (CGAZ ADM0)",
                    single + "geoboundaries-adm0/collection.json",
                    218,
                ),
                Preset(
                    "Oil and NGL pipelines (GEM)",
                    single + "gem-oil-ngl-pipelines/collection.json",
                    1926,
                ),
                Preset(
                    "FEMA flood zones, East Hampton",
                    single + "east-hampton-flood-zones/collection.json",
                    4796,
                ),
                Preset(
                    "Admin boundaries, level 2 (CGAZ ADM2)",
                    single + "geoboundaries-adm2/collection.json",
                    49349,
                ),
                Preset("Parcels, Sandy UT", single + "sandy-parcels/collection.json", 106087),
                Preset(
                    "Census blocks, California", single + "census-blocks-ca/collection.json", 519723
                ),
                Preset(
                    "Airfield features (OpenStreetMap)",
                    single + "osm-airfield-features/collection.json",
                    527293,
                ),
                Preset(
                    "Active fire detections 2025 (FIRMS)",
                    single + "firms-detections-2025/collection.json",
                    58352900,
                ),
            ),
        ),
        PresetTab(
            "Versioned",
            (
                Preset(
                    "Aerodromes (OpenStreetMap, edit history)",
                    versioned + "airports-edits/collection.json",
                    2290,
                ),
                Preset(
                    "Active fire detections, live daily appends",
                    versioned + "firms-detections-live/collection.json",
                    281201,
                ),
                Preset(
                    "Annual mangrove extent",
                    versioned + "mangrove-extent-annual/collection.json",
                    1551714,
                ),
            ),
        ),
        PresetTab(
            "Test fixtures",
            (
                Preset(
                    "Three append snapshots", _FIXTURES + "snapshots_basic/collection.json", 20000
                ),
                Preset(
                    "Snapshots with schema evolution",
                    _FIXTURES + "snapshots_schema_evolution/collection.json",
                    2374,
                ),
                Preset(
                    "Geometry with explicit CRS (EPSG:4269)",
                    _FIXTURES + "geometry_crs/collection.json",
                    3233,
                ),
                Preset(
                    "Geometry with default CRS",
                    _FIXTURES + "geometry_default_crs/collection.json",
                    2374,
                ),
                Preset("Geography column", _FIXTURES + "geography/collection.json", 3233),
                Preset(
                    "Hilbert-sorted points", _FIXTURES + "hilbert_sorted/collection.json", 20000
                ),
                Preset(
                    "Unsorted points (control)",
                    _FIXTURES + "hilbert_unsorted/collection.json",
                    20000,
                ),
            ),
        ),
    )


def tabs_to_text(tabs: tuple[PresetTab, ...]) -> str:
    """The tabs as the JSON stored in settings."""
    return json.dumps(
        [
            {
                "name": tab.name,
                "presets": [
                    {"title": preset.title, "url": preset.url, "rows": preset.rows}
                    for preset in tab.presets
                ],
            }
            for tab in tabs
        ]
    )


def tabs_from_text(text: str) -> tuple[PresetTab, ...]:
    """Stored JSON back into tabs; empty when it is missing or broken.

    Callers fall back to :func:`default_tabs` on empty, so a damaged
    setting heals itself instead of wedging the dialog.
    """
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return ()
    if not isinstance(parsed, list):
        return ()
    tabs = []
    for entry in parsed:
        if not isinstance(entry, dict) or not str(entry.get("name") or ""):
            continue
        tabs.append(PresetTab(str(entry["name"]), _presets_of(entry.get("presets"))))
    return tuple(tabs)


def _presets_of(raw: Any) -> tuple[Preset, ...]:
    if not isinstance(raw, list):
        return ()
    presets = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        title, url = str(entry.get("title") or ""), str(entry.get("url") or "")
        if not url:
            continue
        rows = entry.get("rows")
        presets.append(Preset(title or url, url, rows if isinstance(rows, int) else None))
    return tuple(presets)
