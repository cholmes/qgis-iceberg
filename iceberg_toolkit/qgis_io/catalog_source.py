"""Walk a catalog, whether it is a service or a tree of files.

A catalog answers four questions: what is your configuration, what
namespaces do you hold, what tables are in one, and what is one table's
metadata. A REST service answers them over HTTP; a static catalog
answers them with files at the paths those requests would have used. The
parsing is identical either way - it is the same JSON - so this module
keeps one protocol and two ways of getting the bytes.

A static catalog may also be a STAC tree. STAC says the same things in
its own vocabulary: a Catalog with children, Collections that name an
Iceberg table through the ``iceberg:*`` extension. :mod:`..core.catalog`
already classifies those documents, so a STAC root walks here too, with
its child links standing in for namespaces.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urljoin

from ..core import catalog, localcat, metadata, restcat
from ..core import connections as conn
from ..core.errors import IcebergToolkitError
from . import network


class CatalogSource(Protocol):
    """What the Browser and the data-source widget need of a catalog."""

    def namespaces(self, parent: tuple[str, ...] = ()) -> tuple[tuple[str, ...], ...]:
        """One level of namespaces under ``parent``."""
        ...

    def tables(self, namespace: tuple[str, ...]) -> tuple[restcat.TableName, ...]:
        """The tables one namespace holds."""
        ...

    def load(self, table: restcat.TableName) -> metadata.TableMetadata:
        """One table's parsed metadata."""
        ...


class RestSource:
    """A catalog reached as a REST service."""

    def __init__(self, connection: conn.Connection) -> None:
        self.connection = connection
        self._base = restcat.normalized_base(connection.uri)
        self._prefix: str | None = None

    def _fetch(self, url: str) -> dict[str, Any]:
        return network.fetch_json(url, bearer_token=self.connection.token)

    def prefix(self) -> str:
        """The path prefix the catalog's config imposes, fetched once."""
        if self._prefix is None:
            config = self._fetch(restcat.config_url(self._base, self.connection.warehouse))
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


class StaticSource:
    """A catalog that is a tree of files, local or remote.

    Two layouts answer here, decided on first read and remembered:

    * the REST layout under ``v1/`` that :mod:`..core.localcat` writes
      and the public testbed publishes; and
    * a STAC catalog, whose child links become namespaces and whose
      collections become tables.
    """

    def __init__(self, connection: conn.Connection) -> None:
        self.connection = connection
        self._base = connection.uri.strip()
        self._stac: bool | None = None
        # STAC has no namespace listing to re-read, so the walk is
        # remembered as it goes: namespace path -> the collections under it.
        self._stac_tables: dict[tuple[str, ...], tuple[catalog.ChildRef, ...]] = {}
        self._stac_children: dict[tuple[str, ...], tuple[catalog.ChildRef, ...]] = {}

    # -- getting the bytes ----------------------------------------------

    @property
    def is_local(self) -> bool:
        """Whether this catalog is a folder rather than a URL."""
        return "://" not in self._base

    def _read(self, relative: str) -> dict[str, Any]:
        """One document, by its path relative to the catalog root.

        A local tree suffixes its documents (see
        :data:`..core.localcat.LOCAL_SUFFIX`), a served one usually does
        not, and either may be mirrored to the other. So both names are
        tried, suffixed first on disk and bare first over the network -
        which costs one extra miss only on a tree laid out the other way.
        """
        names = (
            (localcat.local_path(relative), relative)
            if self.is_local
            else (relative, localcat.local_path(relative))
        )
        first: network.FetchError | None = None
        for name in names:
            try:
                return self._read_relative(name)
            except network.FetchError as error:
                first = first or error
        raise first or network.FetchError(relative)

    def _read_relative(self, relative: str) -> dict[str, Any]:
        if self.is_local:
            return network.read_json_file(Path(self._base) / relative)
        base = self._base if self._base.endswith("/") else self._base + "/"
        return network.fetch_json(urljoin(base, relative), bearer_token=self.connection.token)

    def _read_url(self, url: str) -> dict[str, Any]:
        """One document named by an absolute URL or a local path."""
        if "://" not in url:
            return network.read_json_file(Path(url))
        return network.fetch_json(url, bearer_token=self.connection.token)

    # -- which layout ---------------------------------------------------

    def stac(self) -> bool:
        """Whether this catalog speaks STAC rather than the REST layout.

        Decided by whether ``v1/config`` is there, because that file is
        what makes a tree of files a catalog in the REST sense. Its
        absence is the ordinary case for a STAC root, not an error.
        """
        if self._stac is None:
            try:
                self._read(localcat.config_path())
            except network.FetchError:
                self._stac = True
            else:
                self._stac = False
        return self._stac

    # -- the protocol ---------------------------------------------------

    def namespaces(self, parent: tuple[str, ...] = ()) -> tuple[tuple[str, ...], ...]:
        """One level of namespaces under ``parent``."""
        if self.stac():
            return self._stac_namespaces(parent)
        document = self._read(localcat.namespaces_path(parent))
        listed = restcat.parse_namespaces(document)
        if not parent:
            return listed
        # A nested listing repeats the parent's own record in some
        # catalogs; keep only what is genuinely below it.
        return tuple(found for found in listed if len(found) > len(parent))

    def tables(self, namespace: tuple[str, ...]) -> tuple[restcat.TableName, ...]:
        """The tables one namespace holds."""
        if self.stac():
            self._walk_stac(namespace)
            found = self._stac_tables.get(namespace, ())
            return tuple(
                restcat.TableName(namespace=namespace, name=child.title) for child in found
            )
        document = self._read(localcat.tables_path(namespace))
        return restcat.parse_tables(document)

    def load(self, table: restcat.TableName) -> metadata.TableMetadata:
        """One table's parsed metadata."""
        if self.stac():
            return self._load_stac(table)
        document = self._read(localcat.table_path(table.namespace, table.name))
        return self._resolved(document, table)

    def _resolved(
        self,
        document: dict[str, Any],
        table: restcat.TableName,
    ) -> metadata.TableMetadata:
        """A table's metadata from its pointer, fetching it if need be.

        A service embeds the metadata in its answer. A static catalog we
        wrote stores only the location, so that the pointer cannot go
        stale against the table it points at; both are accepted.
        """
        if isinstance(document.get("metadata"), dict):
            embedded, location = restcat.loaded_metadata(document)
            return metadata.parse(embedded, source_url=location or "")
        location = localcat.pointer_location(document)
        return self._table_at(location, table)

    def _table_at(self, url: str, table: restcat.TableName) -> metadata.TableMetadata:
        """The table a URL names, be it metadata or a STAC collection."""
        document = self._read_url(url)
        classified = catalog.classify(document, url)
        if classified.kind == "table":
            return metadata.parse(document, source_url=url)
        if classified.table is not None:
            pointed = classified.table.metadata_url
            return metadata.parse(self._read_url(pointed), source_url=pointed)
        raise catalog_error(table, url)

    # -- the STAC walk --------------------------------------------------

    def _stac_namespaces(self, parent: tuple[str, ...]) -> tuple[tuple[str, ...], ...]:
        self._walk_stac(parent)
        return tuple((*parent, child.title) for child in self._stac_children.get(parent, ()))

    def _walk_stac(self, namespace: tuple[str, ...]) -> None:
        """Read one STAC document and sort its children into the two kinds."""
        if namespace in self._stac_children:
            return
        url = self._stac_url(namespace)
        classified = catalog.classify(self._read_url(url), url)
        children: list[catalog.ChildRef] = []
        tables: list[catalog.ChildRef] = []
        for child in classified.children:
            # A Collection names a table; a Catalog is a level to walk.
            target = tables if catalog.names_a_collection(child.url) else children
            target.append(child)
        self._stac_children[namespace] = tuple(children)
        self._stac_tables[namespace] = tuple(tables)

    def _stac_url(self, namespace: tuple[str, ...]) -> str:
        """Where the document for one level of the STAC tree lives.

        STAC only says where a child is in its parent's document, so
        reaching any level means having read everything above it. A
        caller that jumps straight to a nested namespace is ordinary -
        the Browser does it whenever a tree is restored expanded - so
        the parents are walked here rather than demanded of the caller.
        """
        if not namespace:
            base = self._base
            return base if base.endswith(".json") else base.rstrip("/") + "/catalog.json"
        self._walk_stac(namespace[:-1])
        for child in (
            *self._stac_children.get(namespace[:-1], ()),
            *self._stac_tables.get(namespace[:-1], ()),
        ):
            if child.title == namespace[-1]:
                return child.url
        raise restcat.RestCatalogError(f"no catalog child named {namespace[-1]!r}")

    def _load_stac(self, table: restcat.TableName) -> metadata.TableMetadata:
        self._walk_stac(table.namespace)
        for child in self._stac_tables.get(table.namespace, ()):
            if child.title == table.name:
                return self._table_at(child.url, table)
        raise restcat.RestCatalogError(f"no table named {table.name!r}")


def catalog_error(table: restcat.TableName, url: str) -> Exception:
    """The error for a pointer that leads somewhere unusable."""
    return restcat.RestCatalogError(f"{table.name}: {url} is not an Iceberg table")


def source_for(connection: conn.Connection) -> CatalogSource:
    """The one way to start walking a connection."""
    if connection.is_static:
        return StaticSource(connection)
    return RestSource(connection)


@dataclass(frozen=True)
class Detail:
    """What the list shows about one table, all of it free to learn."""

    rows: int | None
    geometry: str
    crs: str


@dataclass(frozen=True)
class Level:
    """One level of a catalog: what is under it, and what is in it."""

    namespaces: tuple[tuple[str, ...], ...] = ()
    tables: tuple[restcat.TableName, ...] = ()
    details: dict[str, Detail] = field(default_factory=dict)


def read_level(source: CatalogSource, namespace: tuple[str, ...]) -> Level:
    """Read one level of a catalog: its child namespaces and its tables.

    Row counts and geometry come along, because both are arithmetic over
    metadata the walk has to fetch anyway - no scan, so no reason to
    make the user select a row before seeing the numbers that decide
    whether they want it.

    A namespace listing that refuses is not fatal: plenty of catalogs
    reject nested listing while still holding tables.
    """
    try:
        namespaces = source.namespaces(namespace)
    except IcebergToolkitError:
        namespaces = ()
    if namespace:
        # A nested listing sometimes echoes its own parent back.
        namespaces = tuple(found for found in namespaces if len(found) > len(namespace))
        try:
            tables = source.tables(namespace)
        except IcebergToolkitError:
            tables = ()
    else:
        tables = ()
    details: dict[str, Detail] = {}
    for table in tables:
        try:
            parsed = source.load(table)
        except IcebergToolkitError:
            continue
        geometry = parsed.geometry_columns
        details[table.name] = Detail(
            rows=parsed.row_count,
            geometry=geometry[0].name if geometry else "",
            crs=(geometry[0].crs or "") if geometry else "",
        )
    return Level(namespaces=namespaces, tables=tables, details=details)
