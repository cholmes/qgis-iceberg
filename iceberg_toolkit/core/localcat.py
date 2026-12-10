"""A catalog as a tree of files, with no service behind it.

The Iceberg REST protocol is a set of GETs whose answers are JSON. Write
those answers to the paths they would be served from and you have a
catalog that needs no server: a folder on disk, or a prefix on object
storage, walked by the very same parsers in :mod:`.restcat`. The public
iceberg-testbed publishes one this way, so the layout below is not
invented here - it is what already works:

.. code-block:: text

    v1/config
    v1/namespaces                                 the top-level list
    v1/namespaces/{ns}                            one namespace's own record
    v1/namespaces/{ns}/tables                     the tables it holds
    v1/namespaces/{ns}/tables/{table}             one table's pointer

Nested namespaces appear in a URL as a query parameter and here as a
path segment, which is the one place a static tree and a live service
differ in shape rather than in content.

A table's file may carry its whole metadata document inline, as a
service does, or only the ``metadata-location`` pointing at it. This
module writes the pointer alone: a catalog's job is to say where a
table's metadata is, and copying that metadata would only let the copy
go stale.

Pure: every function returns documents and relative paths. Writing them
is :mod:`..qgis_io.localcat_store`'s business.
"""

from __future__ import annotations

from typing import Any

from .errors import IcebergToolkitError
from .restcat import SEPARATOR

#: Served under this, exactly as the protocol's paths read.
PREFIX = "v1"

#: What a document's name gains on a real filesystem.
#:
#: The REST layout needs ``v1/namespaces`` to be both a document (the
#: list of namespaces) and a directory (holding each namespace's own
#: record). Object storage allows that, because its keys only look like
#: paths. A filesystem does not: a name is a file or a directory, never
#: both. So on disk every document gains ``.json``, which collides with
#: nothing, and readers accept a name with or without it.
LOCAL_SUFFIX = ".json"

#: The endpoints a reader may expect from a tree of files. Listing them
#: in ``v1/config`` is how a static catalog says what it cannot do:
#: there is no commit endpoint here, and no table creation.
ENDPOINTS = (
    "GET /v1/{prefix}/namespaces",
    "GET /v1/{prefix}/namespaces/{namespace}",
    "GET /v1/{prefix}/namespaces/{namespace}/tables",
    "GET /v1/{prefix}/namespaces/{namespace}/tables/{table}",
)


class LocalCatalogError(IcebergToolkitError):
    """A local catalog's layout or contents did not hold."""


def local_path(relative: str) -> str:
    """One document's path as it is written on a filesystem.

    See :data:`LOCAL_SUFFIX` for why a local tree differs from a served
    one at all.
    """
    return relative + LOCAL_SUFFIX


def safe_segment(text: str, fallback: str = "unnamed") -> str:
    """``text`` reduced to something safe as a file name.

    A namespace or table name becomes a path segment here, so a name a
    user typed - "Hydrography (NHDPlus HR)" - has to survive as one. We
    keep letters, digits, dash and underscore, fold everything else to a
    single underscore, and lowercase the result so two names that differ
    only in case cannot collide on a case-insensitive filesystem.
    """
    kept = [
        character if character.isalnum() or character in "-_" else "_" for character in text.strip()
    ]
    folded = "".join(kept).strip("_").lower()
    while "__" in folded:
        folded = folded.replace("__", "_")
    return folded or fallback


def _joined(namespace: tuple[str, ...]) -> str:
    """One namespace as a single path segment.

    Multi-level namespaces join on the unit separator, matching what the
    protocol puts in a URL - so a reader that handles the service handles
    the files without a special case.
    """
    if not namespace:
        raise LocalCatalogError("a namespace needs at least one level")
    return SEPARATOR.join(namespace)


def config_path() -> str:
    """Where the client configuration belongs."""
    return f"{PREFIX}/config"


def namespaces_path(parent: tuple[str, ...] = ()) -> str:
    """Where the list of namespaces under ``parent`` belongs."""
    if not parent:
        return f"{PREFIX}/namespaces"
    return f"{PREFIX}/namespaces/{_joined(parent)}"


def namespace_path(namespace: tuple[str, ...]) -> str:
    """Where one namespace's own record belongs."""
    return f"{PREFIX}/namespaces/{_joined(namespace)}"


def tables_path(namespace: tuple[str, ...]) -> str:
    """Where the list of a namespace's tables belongs."""
    return f"{PREFIX}/namespaces/{_joined(namespace)}/tables"


def table_path(namespace: tuple[str, ...], name: str) -> str:
    """Where one table's pointer belongs."""
    if not name:
        raise LocalCatalogError("a table needs a name")
    return f"{PREFIX}/namespaces/{_joined(namespace)}/tables/{name}"


def config_doc() -> dict[str, Any]:
    """The configuration a static catalog answers with.

    No prefix, because a tree of files has nothing to route.
    """
    return {"defaults": {}, "overrides": {}, "endpoints": list(ENDPOINTS)}


def namespaces_doc(namespaces: tuple[tuple[str, ...], ...]) -> dict[str, Any]:
    """The list answer for a set of namespaces."""
    return {"namespaces": [list(namespace) for namespace in namespaces]}


def namespace_doc(
    namespace: tuple[str, ...],
    properties: dict[str, str] | None = None,
) -> dict[str, Any]:
    """One namespace's own record."""
    return {"namespace": list(namespace), "properties": dict(properties or {})}


def tables_doc(
    namespace: tuple[str, ...],
    names: tuple[str, ...],
) -> dict[str, Any]:
    """The list answer for the tables one namespace holds."""
    return {"identifiers": [{"namespace": list(namespace), "name": name} for name in names]}


def table_doc(metadata_location: str, *, reference: bool = True) -> dict[str, Any]:
    """One table's pointer.

    Args:
        metadata_location: Where the table's metadata document lives.
        reference: Whether this catalog merely points at a table someone
            else owns. Recorded so the plugin can keep a borrowed table
            read-only: committing through a pointer we do not own would
            fork the table away from its real catalog, silently.
    """
    if not metadata_location:
        raise LocalCatalogError("a table pointer needs a metadata location")
    document: dict[str, Any] = {"metadata-location": metadata_location}
    if reference:
        document["iceberg-toolkit-reference"] = True
    return document


def is_reference(document: dict[str, Any]) -> bool:
    """Whether a table pointer names a table this catalog does not own."""
    return bool(document.get("iceberg-toolkit-reference"))


def pointer_location(document: dict[str, Any]) -> str:
    """The metadata location a pointer names.

    Raises:
        LocalCatalogError: The document names none.
    """
    location = str(document.get("metadata-location") or "")
    if not location:
        raise LocalCatalogError("the table pointer names no metadata location")
    return location


def names_of(document: dict[str, Any]) -> tuple[str, ...]:
    """The table names a list answer holds, for editing it in place."""
    identifiers = document.get("identifiers")
    if not isinstance(identifiers, list):
        return ()
    return tuple(
        str(raw["name"])
        for raw in identifiers
        if isinstance(raw, dict) and str(raw.get("name") or "")
    )


def namespaces_of(document: dict[str, Any]) -> tuple[tuple[str, ...], ...]:
    """The namespaces a list answer holds, for editing it in place."""
    listed = document.get("namespaces")
    if not isinstance(listed, list):
        return ()
    return tuple(
        tuple(str(level) for level in raw) for raw in listed if isinstance(raw, list) and raw
    )
