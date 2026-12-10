"""Write a catalog that is a tree of files.

The only writer. :mod:`..core.localcat` says what each document holds
and where it belongs; this puts it on disk and keeps the listings beside
it consistent, because a catalog whose listing disagrees with its
contents is worse than no catalog.

What a static catalog cannot do is commit: there is no compare-and-swap
in a filesystem, so two writers racing would simply lose one another's
work. That is acceptable here - one person's own catalog on their own
machine - and it is why nothing in this module pretends to be atomic
beyond writing each file in one go.

Registering a table someone else owns records a pointer, not ownership.
Their catalog still holds the authoritative one, so such entries are
marked as references and stay read-only; committing through one would
fork the table away from its real catalog without saying so.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from ..core import localcat, restcat
from ..core.errors import IcebergToolkitError

if TYPE_CHECKING:
    from pathlib import Path


class StoreError(IcebergToolkitError):
    """A local catalog could not be written."""


def _path(root: Path, relative: str) -> Path:
    return root / localcat.local_path(relative)


def _read(root: Path, relative: str) -> dict[str, Any]:
    """One document, or an empty one when it is not there yet."""
    path = _path(root, relative)
    if not path.exists():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise StoreError(f"{path} is unreadable: {error}") from error
    return parsed if isinstance(parsed, dict) else {}


def _write(root: Path, relative: str, document: dict[str, Any]) -> None:
    path = _path(root, relative)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, indent=1), encoding="utf-8")
    except OSError as error:
        raise StoreError(f"could not write {path}: {error}") from error


def initialize(root: Path) -> None:
    """Make ``root`` a catalog, if it is not one already.

    Idempotent: an existing catalog keeps its namespaces and tables.
    """
    if not _read(root, localcat.config_path()):
        _write(root, localcat.config_path(), localcat.config_doc())
    if not _read(root, localcat.namespaces_path()):
        _write(root, localcat.namespaces_path(), localcat.namespaces_doc(()))


def namespaces(root: Path) -> tuple[tuple[str, ...], ...]:
    """The namespaces this catalog lists."""
    return localcat.namespaces_of(_read(root, localcat.namespaces_path()))


def table_names(root: Path, namespace: tuple[str, ...]) -> tuple[str, ...]:
    """The tables one namespace lists."""
    return localcat.names_of(_read(root, localcat.tables_path(namespace)))


def add_namespace(root: Path, namespace: tuple[str, ...]) -> None:
    """List ``namespace``, and give it an empty table list.

    Idempotent, so adding a table to a namespace can simply ensure it.
    """
    initialize(root)
    listed = namespaces(root)
    if namespace not in listed:
        _write(
            root,
            localcat.namespaces_path(),
            localcat.namespaces_doc((*listed, namespace)),
        )
    if not _read(root, localcat.namespace_path(namespace)):
        _write(root, localcat.namespace_path(namespace), localcat.namespace_doc(namespace))
    if not _read(root, localcat.tables_path(namespace)):
        _write(root, localcat.tables_path(namespace), localcat.tables_doc(namespace, ()))


def remove_namespace(root: Path, namespace: tuple[str, ...]) -> None:
    """Unlist ``namespace`` and drop the pointers it held.

    Only pointers go: a table's own data and metadata live wherever they
    live, and this catalog never owned them enough to delete them.
    """
    listed = tuple(found for found in namespaces(root) if found != namespace)
    _write(root, localcat.namespaces_path(), localcat.namespaces_doc(listed))
    for name in table_names(root, namespace):
        _path(root, localcat.table_path(namespace, name)).unlink(missing_ok=True)
    _path(root, localcat.tables_path(namespace)).unlink(missing_ok=True)
    _path(root, localcat.namespace_path(namespace)).unlink(missing_ok=True)


def register(
    root: Path,
    namespace: tuple[str, ...],
    name: str,
    metadata_location: str,
    *,
    reference: bool = True,
) -> restcat.TableName:
    """Point this catalog at a table, creating the namespace if needed.

    Args:
        root: The catalog's folder.
        namespace: Where to list it.
        name: What to call it here; reduced to a usable file name.
        metadata_location: Where the table's metadata document lives.
        reference: Whether the table belongs to someone else. True by
            default, because pointing at a published table is the common
            case and the safe assumption.

    Returns:
        The identifier the table now has in this catalog.

    Raises:
        StoreError: A table of that name is already listed here.
    """
    safe = localcat.safe_segment(name)
    add_namespace(root, namespace)
    listed = table_names(root, namespace)
    if safe in listed:
        raise StoreError(f"{'.'.join((*namespace, safe))} is already in this catalog")
    _write(
        root,
        localcat.table_path(namespace, safe),
        localcat.table_doc(metadata_location, reference=reference),
    )
    _write(
        root,
        localcat.tables_path(namespace),
        localcat.tables_doc(namespace, (*listed, safe)),
    )
    return restcat.TableName(namespace=namespace, name=safe)


def unregister(root: Path, table: restcat.TableName) -> None:
    """Stop pointing at a table. Its data is untouched."""
    listed = table_names(root, table.namespace)
    kept = tuple(name for name in listed if name != table.name)
    _write(
        root,
        localcat.tables_path(table.namespace),
        localcat.tables_doc(table.namespace, kept),
    )
    _path(root, localcat.table_path(table.namespace, table.name)).unlink(missing_ok=True)


def is_reference(root: Path, table: restcat.TableName) -> bool:
    """Whether this catalog merely points at ``table``."""
    document = _read(root, localcat.table_path(table.namespace, table.name))
    return localcat.is_reference(document)
