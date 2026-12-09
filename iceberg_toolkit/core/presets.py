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
_STANDALONE = _TESTBED + "standalone/"
_HYDROGRAPHY = _TESTBED + "hydrography/"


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
    """The tabs a fresh install starts with: the public test tables.

    The three tabs mirror the testbed's own three groups: unrelated
    standalone tables, the NHDPlus HR tables that join to each other, and
    the iceberg-go geospatial fixtures.
    """
    return (
        PresetTab("Testbed", _standalone()),
        PresetTab("Hydrography (NHDPlus HR)", _hydrography()),
        PresetTab("Test fixtures", _fixtures()),
    )


def _standalone() -> tuple[Preset, ...]:
    """The 13 unrelated tables, smallest first."""
    at = _STANDALONE
    return (
        Preset(
            "Water extent, Pakistan flood 2025 (UNOSAT)",
            at + "unosat-pakistan-flood-2025/collection.json",
            45,
        ),
        Preset("Aerodromes of Switzerland (FOCA)", at + "ch-aerodromes/collection.json", 87),
        Preset("Country boundaries (CGAZ ADM0)", at + "geoboundaries-adm0/collection.json", 218),
        Preset("Oil and NGL pipelines (GEM)", at + "gem-oil-ngl-pipelines/collection.json", 1926),
        Preset(
            "Aerodromes, edit history (OpenStreetMap)", at + "airports-edits/collection.json", 2290
        ),
        Preset(
            "FEMA flood zones, East Hampton", at + "east-hampton-flood-zones/collection.json", 4796
        ),
        Preset(
            "Admin boundaries, level 2 (CGAZ ADM2)",
            at + "geoboundaries-adm2/collection.json",
            49349,
        ),
        Preset("Parcels, Sandy UT", at + "sandy-parcels/collection.json", 106087),
        Preset("Census blocks, California", at + "census-blocks-ca/collection.json", 519723),
        Preset(
            "Airfield features (OpenStreetMap)",
            at + "osm-airfield-features/collection.json",
            527293,
        ),
        Preset(
            "Active fire detections, live daily appends",
            at + "firms-detections-live/collection.json",
            953577,
        ),
        Preset("Annual mangrove extent", at + "mangrove-extent-annual/collection.json", 1551714),
        Preset(
            "Active fire detections 2025 (FIRMS)",
            at + "firms-detections-2025/collection.json",
            58352900,
        ),
    )


def _hydrography() -> tuple[Preset, ...]:
    """The 15 NHDPlus HR tables for California, which join to each other.

    They are also reachable as a whole through the static Iceberg REST
    catalog at ``hydrography/iceberg-rest``, which the Browser panel's
    "Iceberg Catalogs" entry takes as a connection URI.
    """
    at = _HYDROGRAPHY
    return (
        Preset("NHD feature codes (attributes only)", at + "nhd-fcode/collection.json", 122),
        Preset("WBD HU2 regions", at + "wbd-hu2/collection.json", 3),
        Preset("WBD HU4 subregions", at + "wbd-hu4/collection.json", 13),
        Preset("WBD HU6 basins", at + "wbd-hu6/collection.json", 19),
        Preset("WBD HU8 subbasins", at + "wbd-hu8/collection.json", 131),
        Preset("WBD HU10 watersheds", at + "wbd-hu10/collection.json", 1024),
        Preset("WBD HU12 subwatersheds", at + "wbd-hu12/collection.json", 4453),
        Preset("NHD area features", at + "nhd-area/collection.json", 13245),
        Preset("NHDPlus HR sinks", at + "nhdplus-sink/collection.json", 29270),
        Preset("NHD waterbodies", at + "nhd-waterbody/collection.json", 112407),
        Preset("NHDPlus HR catchments", at + "nhdplus-catchment/collection.json", 1829200),
        Preset("NHDPlus HR flowlines", at + "nhd-flowline/collection.json", 1943065),
        Preset(
            "NHDPlus HR flowline value-added attributes (attributes only)",
            at + "nhdplus-flowline-vaa/collection.json",
            1871527,
        ),
        Preset(
            "NHDPlus HR EROM mean annual flow (attributes only)",
            at + "nhdplus-eromma/collection.json",
            1871527,
        ),
        Preset(
            "NHDPlus HR flow network (attributes only)",
            at + "nhdplus-flow/collection.json",
            2726386,
        ),
    )


def _fixtures() -> tuple[Preset, ...]:
    """The iceberg-go geospatial test fixtures."""
    at = _FIXTURES
    return (
        Preset("Three append snapshots", at + "snapshots_basic/collection.json", 20000),
        Preset(
            "Snapshots with schema evolution",
            at + "snapshots_schema_evolution/collection.json",
            2374,
        ),
        Preset("Geometry with explicit CRS (EPSG:4269)", at + "geometry_crs/collection.json", 3233),
        Preset("Geometry with default CRS", at + "geometry_default_crs/collection.json", 2374),
        Preset("Geography column", at + "geography/collection.json", 3233),
        Preset("Hilbert-sorted points", at + "hilbert_sorted/collection.json", 20000),
        Preset("Unsorted points (control)", at + "hilbert_unsorted/collection.json", 20000),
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
