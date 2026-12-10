"""The catalogs a user has connected to, and how they are stored and shared.

One record covers every place a table can come from, because there is
only one idea here: a catalog. A remote Iceberg REST service is one
(``KIND_REST``). So is a tree of JSON files laid out as REST responses
(``KIND_STATIC``) - which needs no server at all, so it works equally as
a folder on disk or a prefix on object storage. A user's own group of
hand-added tables is therefore not a separate concept: it is a static
catalog they own, whose namespaces are the groups.

A connection the user owns may be written to; one they merely point at
may not. Registering someone else's table in a catalog you own records a
pointer, not ownership - the table's real catalog still holds the
authoritative one - so such entries stay read-only and are marked as
references.

This module is pure: the record, its settings round-trip, and the
connections exchange file. It never touches QgsSettings or the disk.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any
from xml.etree import ElementTree as ET  # nosec B405 - see _without_declarations

from .errors import IcebergToolkitError

KIND_REST = "rest"
KIND_STATIC = "static"
KINDS = (KIND_REST, KIND_STATIC)

#: The root element of our connections exchange file. QGIS dispatches on
#: a closed list of its own roots (``qgsPgConnections`` and friends), so a
#: plugin cannot join that set and needs one of its own.
EXCHANGE_ROOT = "qgsIcebergConnections"
EXCHANGE_VERSION = "1.0"

#: The catalog a fresh install writes its own tables to.
MY_CATALOG = "My Catalog"

_TESTBED = "https://data.source.coop/portolan-mirrors/iceberg-testbed/"
_FIXTURES = "https://data.source.coop/c-loftus/iceberg-geo-test-fixtures/"


class ExchangeError(IcebergToolkitError):
    """A file offered as a connections exchange file was not one."""


@dataclass(frozen=True)
class Connection:
    """One catalog the user has connected to.

    Attributes:
        name: How the user refers to it, and its identity in settings -
            the same choice QGIS makes for every other provider.
        kind: One of :data:`KINDS`.
        uri: A service root for ``KIND_REST``; a directory path or a base
            URL for ``KIND_STATIC``.
        warehouse: The REST ``warehouse`` parameter, when one is needed.
        token: A bearer token, until QgsAuthManager holds it instead.
        owned: Whether the plugin may write to this catalog. True only
            for a static catalog on the user's own disk.
        hidden: Dotted table identifiers the user does not want to see.
    """

    name: str
    kind: str = KIND_REST
    uri: str = ""
    warehouse: str = ""
    token: str = ""
    owned: bool = False
    hidden: tuple[str, ...] = ()

    @property
    def is_static(self) -> bool:
        """Whether this catalog is a tree of files rather than a service."""
        return self.kind == KIND_STATIC

    @property
    def writable(self) -> bool:
        """Whether the plugin may register tables here."""
        return self.owned and self.is_static

    def hides(self, identifier: str) -> bool:
        """Whether ``identifier`` is one the user has hidden."""
        return identifier in self.hidden


def identifier(namespace: tuple[str, ...], name: str) -> str:
    """One table's dotted identifier, as the hidden list records it."""
    return ".".join((*namespace, name))


def hide(connection: Connection, table_id: str) -> Connection:
    """``connection`` with ``table_id`` hidden; unchanged if already so."""
    if table_id in connection.hidden:
        return connection
    return replace(connection, hidden=(*connection.hidden, table_id))


def unhide(connection: Connection, table_id: str) -> Connection:
    """``connection`` with ``table_id`` shown again."""
    kept = tuple(held for held in connection.hidden if held != table_id)
    return replace(connection, hidden=kept)


def seeded() -> tuple[Connection, ...]:
    """What a fresh install starts with: the public test catalogs.

    These replace the hardcoded list of table URLs earlier versions
    carried. Each is a static catalog, so the plugin walks the published
    tree instead of holding a copy of its contents.
    """
    return (
        Connection(name="Iceberg Testbed", kind=KIND_STATIC, uri=_TESTBED),
        Connection(name="Test Fixtures", kind=KIND_STATIC, uri=_FIXTURES),
    )


def _kind_of(raw: Any) -> str:
    kind = str(raw or "")
    return kind if kind in KINDS else KIND_REST


def _hidden_of(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(str(held) for held in raw if isinstance(held, str) and held)


def to_fields(connection: Connection) -> dict[str, str]:
    """One connection as the flat string fields a settings group holds.

    QGIS stores a connection as named keys under a group named for the
    connection, so the name is the group and does not repeat here.
    Everything is a string: settings backends differ on how they carry
    lists and booleans, and a string round-trips the same everywhere.
    """
    return {
        "kind": connection.kind,
        "uri": connection.uri,
        "warehouse": connection.warehouse,
        "token": connection.token,
        "owned": "true" if connection.owned else "false",
        "hidden": json.dumps(list(connection.hidden)),
    }


def from_fields(name: str, fields: dict[str, str]) -> Connection:
    """One connection back out of a settings group's fields."""
    try:
        hidden = json.loads(fields.get("hidden") or "[]")
    except (TypeError, ValueError):
        hidden = []
    return Connection(
        name=name,
        kind=_kind_of(fields.get("kind")),
        uri=str(fields.get("uri") or ""),
        warehouse=str(fields.get("warehouse") or ""),
        token=str(fields.get("token") or ""),
        owned=str(fields.get("owned") or "").lower() == "true",
        hidden=_hidden_of(hidden),
    )


def to_text(connections: tuple[Connection, ...]) -> str:
    """The connections as the JSON a settings value holds."""
    return json.dumps(
        [
            {
                "name": connection.name,
                "kind": connection.kind,
                "uri": connection.uri,
                "warehouse": connection.warehouse,
                "token": connection.token,
                "owned": connection.owned,
                "hidden": list(connection.hidden),
            }
            for connection in connections
        ]
    )


def from_text(text: str) -> tuple[Connection, ...]:
    """Stored JSON back into connections; empty when missing or broken.

    Tolerant on purpose: a settings value written by another version, or
    half-edited by hand, should cost the user their damaged entries and
    nothing more.
    """
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return ()
    if not isinstance(parsed, list):
        return ()
    found = []
    for raw in parsed:
        if not isinstance(raw, dict):
            continue
        uri = str(raw.get("uri") or "")
        name = str(raw.get("name") or uri)
        if not name:
            continue
        found.append(
            Connection(
                name=name,
                kind=_kind_of(raw.get("kind")),
                uri=uri,
                warehouse=str(raw.get("warehouse") or ""),
                token=str(raw.get("token") or ""),
                owned=bool(raw.get("owned")),
                hidden=_hidden_of(raw.get("hidden")),
            )
        )
    return tuple(found)


def to_exchange_xml(
    connections: tuple[Connection, ...],
    *,
    with_credentials: bool = False,
) -> str:
    """The connections as a file the user can hand to someone else.

    ``owned`` and ``hidden`` never travel: a path on one machine means
    nothing on another, and one person's hidden tables are not another's
    preference. A token travels only when ``with_credentials`` says so,
    because an exchange file is made to be shared.
    """
    root = ET.Element(EXCHANGE_ROOT, {"version": EXCHANGE_VERSION})
    for connection in connections:
        attributes = {
            "name": connection.name,
            "kind": connection.kind,
            "uri": connection.uri,
        }
        if connection.warehouse:
            attributes["warehouse"] = connection.warehouse
        if with_credentials and connection.token:
            attributes["token"] = connection.token
        ET.SubElement(root, "iceberg", attributes)
    return ET.tostring(root, encoding="unicode")


def _without_declarations(text: str) -> str:
    """``text``, having checked it declares no doctype or entities.

    An exchange file arrives from wherever the user got it, so it is
    untrusted input. The attack worth caring about is entity expansion -
    a small file that unpacks into gigabytes, or one that names an
    external entity to read a local file. The usual answer, defusedxml,
    is a third-party package, and the core of this plugin may import
    only the standard library; so instead we refuse the declarations
    those attacks need. A connections file has no legitimate use for
    either, which is what makes the refusal free.
    """
    stripped = text.lstrip()
    lowered = text.lower()
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise ExchangeError("a connections file may not declare a doctype or entities")
    if not stripped:
        raise ExchangeError("the file is empty")
    return text


def from_exchange_xml(text: str) -> tuple[Connection, ...]:
    """Connections out of an exchange file.

    Raises:
        ExchangeError: The text is empty, declares a doctype or entities
            (see :func:`_without_declarations`), is not XML, or is not
            our exchange format. Refusing another provider's file by its
            root element is what QGIS does, and it keeps a confusing
            partial import from looking like a successful one.
    """
    try:
        # _without_declarations refuses the doctype and entity
        # declarations that make ElementTree parsing unsafe.
        root = ET.fromstring(_without_declarations(text))  # noqa: S314 # nosec B314
    except ET.ParseError as error:
        raise ExchangeError(str(error)) from error
    if root.tag != EXCHANGE_ROOT:
        raise ExchangeError(root.tag)
    found = []
    for element in root.findall("iceberg"):
        uri = str(element.get("uri") or "")
        name = str(element.get("name") or uri)
        if not name:
            continue
        found.append(
            Connection(
                name=name,
                kind=_kind_of(element.get("kind")),
                uri=uri,
                warehouse=str(element.get("warehouse") or ""),
                token=str(element.get("token") or ""),
            )
        )
    return tuple(found)
