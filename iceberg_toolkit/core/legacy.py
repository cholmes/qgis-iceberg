"""Read the settings shapes earlier versions wrote, once.

Up to v0.2 the plugin kept two unrelated lists: REST catalog connections
under ``IcebergToolkit/catalogs``, and "preset tabs" of individual table
URLs under ``IcebergToolkit/preset_tabs``. Both are gone - there is one
notion of a catalog now - but a user who already has them should not
lose them, so this module turns each old payload into the new world:

* a saved catalog connection becomes a :class:`~.connections.Connection`;
* a preset tab becomes a namespace in the user's own catalog, and each
  preset in it a table registered there.

Pure, and deliberately forgiving: a payload half-written by a older
version should cost its damaged entries and nothing else. Once the
migration has run the old keys are cleared, so this is read once per
profile and never again.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .connections import KIND_REST, Connection
from .localcat import safe_segment


@dataclass(frozen=True)
class LegacyTable:
    """One table an old preset tab held, ready to register.

    Attributes:
        namespace: The tab's name became the group, so it becomes the
            namespace the table is registered under - reduced to
            something usable as a path segment.
        title: What the user saw in the list, kept as the table's name
            and likewise reduced.
        url: Where the table's metadata or STAC collection lives.
    """

    namespace: str
    title: str
    url: str


def catalogs(text: str) -> tuple[Connection, ...]:
    """Old saved REST connections as connections.

    The old record had no kind, because everything it could hold was a
    REST service.
    """
    return tuple(
        Connection(
            name=str(raw.get("name") or raw["uri"]),
            kind=KIND_REST,
            uri=str(raw["uri"]),
            warehouse=str(raw.get("warehouse") or ""),
            token=str(raw.get("token") or ""),
        )
        for raw in _entries(text)
        if str(raw.get("uri") or "")
    )


def preset_tables(text: str) -> tuple[LegacyTable, ...]:
    """Old preset tabs as tables to register in the user's own catalog."""
    found = []
    for raw in _entries(text):
        name = str(raw.get("name") or "")
        if not name:
            continue
        listed = raw.get("presets")
        if not isinstance(listed, list):
            continue
        for entry in listed:
            if not isinstance(entry, dict):
                continue
            url = str(entry.get("url") or "")
            if not url:
                continue
            found.append(
                LegacyTable(
                    namespace=safe_segment(name),
                    title=safe_segment(str(entry.get("title") or url)),
                    url=url,
                )
            )
    return tuple(found)


def _entries(text: str) -> tuple[dict[str, Any], ...]:
    """The dicts a stored JSON list holds; empty when it holds none."""
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return ()
    if not isinstance(parsed, list):
        return ()
    return tuple(raw for raw in parsed if isinstance(raw, dict))
