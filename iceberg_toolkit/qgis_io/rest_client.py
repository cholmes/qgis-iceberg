"""Talk to one Iceberg REST catalog through QGIS's network stack.

The pure half (URLs, parsing) lives in core/restcat.py; this half
fetches. Every method blocks, so call them off the GUI thread - the
Browser panel already builds children in a worker thread, which is
where these run.
"""

from __future__ import annotations

from typing import Any

from ..core import metadata, restcat
from . import network


class RestCatalog:
    """One catalog connection, with its config fetched on first use."""

    def __init__(self, entry: restcat.CatalogEntry) -> None:
        self.entry = entry
        self._base = restcat.normalized_base(entry.uri)
        self._prefix: str | None = None

    def _fetch(self, url: str) -> dict[str, Any]:
        return network.fetch_json(url, bearer_token=self.entry.token)

    def prefix(self) -> str:
        """The path prefix the catalog's config imposes, fetched once."""
        if self._prefix is None:
            config = self._fetch(restcat.config_url(self._base, self.entry.warehouse))
            self._prefix = restcat.prefix_of(config)
        return self._prefix

    def namespaces(self, parent: tuple[str, ...] = ()) -> tuple[tuple[str, ...], ...]:
        """One level of namespaces under ``parent``."""
        url = restcat.namespaces_url(self._base, self.prefix(), parent)
        return restcat.parse_namespaces(self._fetch(url))

    def tables(self, namespace: tuple[str, ...]) -> tuple[restcat.TableName, ...]:
        """The tables one namespace holds."""
        url = restcat.tables_url(self._base, self.prefix(), namespace)
        return restcat.parse_tables(self._fetch(url))

    def load(self, table: restcat.TableName) -> metadata.TableMetadata:
        """One table's parsed metadata, sourced at its metadata-location."""
        url = restcat.table_url(self._base, self.prefix(), table)
        document, location = restcat.loaded_metadata(self._fetch(url))
        return metadata.parse(document, source_url=location or url)
