"""Tell what an opened JSON document is and find the Iceberg tables in it.

The plugin accepts three kinds of URL: a table's own ``metadata.json``, a
STAC Collection that names its table through the ``iceberg:*`` extension,
and a STAC Catalog whose children eventually reach such collections. This
module classifies a parsed document and extracts table references; it
never fetches anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin

ICEBERG_MEDIA_TYPE = "application/vnd.apache.iceberg+json"


@dataclass(frozen=True)
class TableRef:
    """A pointer to one Iceberg table."""

    metadata_url: str
    title: str
    row_count: int | None = None
    description: str | None = None


@dataclass(frozen=True)
class ChildRef:
    """A pointer to a STAC child document worth walking into."""

    url: str
    title: str


@dataclass(frozen=True)
class Classified:
    """What a document turned out to be."""

    kind: str  # "table" | "collection" | "catalog" | "other"
    table: TableRef | None = None
    children: tuple[ChildRef, ...] = ()


def classify(document: dict[str, Any], base_url: str) -> Classified:
    """Say what ``document`` is and what it points at.

    Args:
        document: The parsed JSON document.
        base_url: Where the document was fetched from; relative links
            resolve against it.
    """
    if "format-version" in document and "table-uuid" in document:
        return Classified(
            kind="table",
            table=TableRef(metadata_url=base_url, title=_table_title(document, base_url)),
        )
    stac_type = document.get("type")
    if stac_type == "Collection":
        table = collection_table(document, base_url)
        return Classified(kind="collection", table=table, children=_children(document, base_url))
    if stac_type == "Catalog":
        return Classified(kind="catalog", children=_children(document, base_url))
    return Classified(kind="other")


def collection_table(document: dict[str, Any], base_url: str) -> TableRef | None:
    """The Iceberg table a STAC Collection names, or None.

    Looks at ``iceberg:metadata_location`` first, then at any asset whose
    media type is the Iceberg one.
    """
    title = str(document.get("title") or document.get("id") or base_url)
    row_count = _maybe_int(document.get("table:row_count"))
    description = document.get("description")
    location = document.get("iceberg:metadata_location")
    if isinstance(location, str) and location:
        return TableRef(
            metadata_url=urljoin(base_url, location),
            title=title,
            row_count=row_count,
            description=description,
        )
    for asset in dict(document.get("assets") or {}).values():
        if asset.get("type") == ICEBERG_MEDIA_TYPE and asset.get("href"):
            return TableRef(
                metadata_url=urljoin(base_url, str(asset["href"])),
                title=title,
                row_count=row_count,
                description=description,
            )
    return None


def _children(document: dict[str, Any], base_url: str) -> tuple[ChildRef, ...]:
    children = []
    for link in document.get("links") or ():
        if link.get("rel") == "child" and link.get("href"):
            href = str(link["href"])
            children.append(
                ChildRef(url=urljoin(base_url, href), title=str(link.get("title") or href))
            )
    return tuple(children)


def _table_title(document: dict[str, Any], base_url: str) -> str:
    location = str(document.get("location") or "")
    tail = location.rstrip("/").rsplit("/", 1)[-1] if location else ""
    return tail or base_url.rsplit("/", 1)[-1]


def _maybe_int(value: Any) -> int | None:
    try:
        return None if value is None else int(value)
    except (TypeError, ValueError):
        return None


def _leaf(text: str) -> str:
    """The last path segment of a link, without any query string."""
    path = text.strip().split("?", 1)[0].rstrip("/")
    return path.rsplit("/", 1)[-1].lower()


def names_a_collection(text: str) -> bool:
    """Whether a child link points at a Collection rather than a Catalog.

    STAC does not say in the link which kind a child is, and fetching
    every child just to find out would make opening a catalog cost one
    request per entry. The filename convention settles it: a Collection
    is served as ``collection.json``. A child that turns out otherwise
    still reads correctly - it is simply walked as a level.
    """
    return _leaf(text) == "collection.json"


def looks_like_table_link(text: str) -> bool:
    """Whether dropped text plausibly points at an Iceberg table.

    A table's own ``*.metadata.json``, or a STAC ``collection.json`` /
    ``catalog.json`` that can name one. Query strings are tolerated.
    """
    name = _leaf(text)
    return name.endswith(".metadata.json") or name in ("collection.json", "catalog.json")
