"""Iceberg REST catalog: the URLs to call and the answers they give.

An Iceberg catalog proper is a REST service (Polaris, Lakekeeper,
Cloudflare R2 Data Catalog, S3 Tables, ...) speaking the Iceberg REST
catalog API: namespaces hold tables, and loading a table returns its
full metadata document. This module is the pure half - URL builders and
response parsers; it never fetches anything, so it tests headless and
stays vendorable.

The flow (rest-protocol.md): ``GET /v1/config?warehouse=...`` first,
whose ``overrides.prefix`` slots into every later path; then
``GET /v1/{prefix}/namespaces`` (one level at a time, children via the
``parent`` query parameter), ``.../namespaces/{ns}/tables``, and
``.../tables/{name}`` whose response carries ``metadata`` and
``metadata-location``. Multi-level namespaces join on the unit
separator (0x1F) wherever one lands in a URL.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from .errors import IcebergToolkitError

SEPARATOR = "\x1f"


class RestCatalogError(IcebergToolkitError):
    """A REST catalog answer did not hold what the protocol promises."""


@dataclass(frozen=True)
class TableName:
    """One table's identifier: its namespace path and its name."""

    namespace: tuple[str, ...]
    name: str


def normalized_base(uri: str) -> str:
    """A catalog URI as the base every path builds on.

    Users paste the service root with or without a trailing slash or a
    trailing ``/v1``; both normalize away.
    """
    base = uri.strip().rstrip("/")
    return base.removesuffix("/v1")


def config_url(base: str, warehouse: str = "") -> str:
    """Where the client's configuration comes from."""
    url = f"{base}/v1/config"
    if warehouse:
        url += f"?warehouse={quote(warehouse, safe='')}"
    return url


def prefix_of(config: dict[str, Any]) -> str:
    """The path prefix the config response imposes, or empty for none."""
    overrides = config.get("overrides")
    if isinstance(overrides, dict) and overrides.get("prefix"):
        return str(overrides["prefix"])
    defaults = config.get("defaults")
    if isinstance(defaults, dict) and defaults.get("prefix"):
        return str(defaults["prefix"])
    return ""


def _root(base: str, prefix: str) -> str:
    return f"{base}/v1/{quote(prefix, safe='')}" if prefix else f"{base}/v1"


def namespaces_url(base: str, prefix: str, parent: tuple[str, ...] = ()) -> str:
    """Where one level of namespaces is listed."""
    url = f"{_root(base, prefix)}/namespaces"
    if parent:
        url += f"?parent={quote(SEPARATOR.join(parent), safe='')}"
    return url


def parse_namespaces(document: dict[str, Any]) -> tuple[tuple[str, ...], ...]:
    """The namespace paths a namespaces answer lists."""
    raw = document.get("namespaces")
    if not isinstance(raw, list):
        raise RestCatalogError("the catalog's namespaces answer has no namespaces list")
    return tuple(
        tuple(str(part) for part in entry) for entry in raw if isinstance(entry, list) and entry
    )


def tables_url(base: str, prefix: str, namespace: tuple[str, ...]) -> str:
    """Where a namespace's tables are listed."""
    encoded = quote(SEPARATOR.join(namespace), safe="")
    return f"{_root(base, prefix)}/namespaces/{encoded}/tables"


def parse_tables(document: dict[str, Any]) -> tuple[TableName, ...]:
    """The table identifiers a tables answer lists."""
    raw = document.get("identifiers")
    if not isinstance(raw, list):
        raise RestCatalogError("the catalog's tables answer has no identifiers list")
    found = []
    for entry in raw:
        if not isinstance(entry, dict) or not entry.get("name"):
            continue
        namespace = entry.get("namespace")
        parts = tuple(str(part) for part in namespace) if isinstance(namespace, list) else ()
        found.append(TableName(parts, str(entry["name"])))
    return tuple(found)


def table_url(base: str, prefix: str, table: TableName) -> str:
    """Where one table loads from."""
    encoded = quote(SEPARATOR.join(table.namespace), safe="")
    return f"{_root(base, prefix)}/namespaces/{encoded}/tables/{quote(table.name, safe='')}"


def loaded_metadata(document: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """A load-table answer's metadata document and metadata location."""
    metadata = document.get("metadata")
    if not isinstance(metadata, dict):
        raise RestCatalogError("the catalog's load-table answer has no metadata")
    return metadata, str(document.get("metadata-location") or "")


@dataclass(frozen=True)
class CatalogEntry:
    """One saved catalog connection, as stored in settings."""

    name: str
    uri: str
    warehouse: str = ""
    token: str = ""


def entries_to_text(entries: tuple[CatalogEntry, ...]) -> str:
    """The saved connections as the JSON stored in settings."""
    import json

    return json.dumps(
        [
            {
                "name": entry.name,
                "uri": entry.uri,
                "warehouse": entry.warehouse,
                "token": entry.token,
            }
            for entry in entries
        ]
    )


def entries_from_text(text: str) -> tuple[CatalogEntry, ...]:
    """Stored JSON back into connections; empty when missing or broken."""
    import json

    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return ()
    if not isinstance(parsed, list):
        return ()
    entries = []
    for raw in parsed:
        if not isinstance(raw, dict) or not str(raw.get("uri") or ""):
            continue
        uri = str(raw["uri"])
        entries.append(
            CatalogEntry(
                name=str(raw.get("name") or uri),
                uri=uri,
                warehouse=str(raw.get("warehouse") or ""),
                token=str(raw.get("token") or ""),
            )
        )
    return tuple(entries)
