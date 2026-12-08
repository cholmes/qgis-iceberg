"""Read an Iceberg table metadata document.

The plugin reads static, catalog-free Iceberg tables: a ``metadata.json``
URL is the table. This module turns that document into plain frozen values
the rest of the plugin plans from — snapshots for the history panel and
time travel, the geometry column and its CRS for layer building, and refs
for tags. It never fetches anything; callers hand it a parsed JSON dict.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any

from .errors import MetadataError

Json = dict[str, Any]

GEOMETRY_PREFIX = "geometry("
GEOGRAPHY_PREFIX = "geography("
MAIN_BRANCH = "main"


@dataclass(frozen=True)
class Column:
    """One column of the table's current schema."""

    field_id: int
    name: str
    type: str | Json
    required: bool

    @property
    def is_geometry(self) -> bool:
        """Whether the column holds Iceberg v3 geometry or geography."""
        return isinstance(self.type, str) and self.type.startswith(
            (GEOMETRY_PREFIX, GEOGRAPHY_PREFIX)
        )

    @property
    def crs(self) -> str | None:
        """The CRS of a geometry column, such as "OGC:CRS84", else None."""
        if not self.is_geometry:
            return None
        inside = str(self.type).split("(", 1)[1].rstrip(")")
        return inside or "OGC:CRS84"


@dataclass(frozen=True)
class Snapshot:
    """One snapshot of the table."""

    snapshot_id: int
    timestamp_ms: int
    manifest_list: str
    sequence_number: int | None = None
    schema_id: int | None = None
    parent_snapshot_id: int | None = None
    summary: Json = field(default_factory=dict)

    @property
    def operation(self) -> str:
        """What the snapshot did: append, overwrite, delete, or replace."""
        return str(self.summary.get("operation", ""))

    @property
    def total_records(self) -> int | None:
        """The row count the snapshot's summary claims, when it names one."""
        value = self.summary.get("total-records")
        return int(value) if value is not None else None

    @property
    def when(self) -> dt.datetime:
        """The snapshot's commit time, timezone-aware UTC."""
        return dt.datetime.fromtimestamp(self.timestamp_ms / 1000, tz=dt.UTC)


@dataclass(frozen=True)
class Ref:
    """A named reference: the main branch or a tag."""

    name: str
    snapshot_id: int
    type: str  # "branch" or "tag"


@dataclass(frozen=True)
class TableMetadata:
    """Everything the plugin needs from one metadata.json document."""

    format_version: int
    table_uuid: str
    location: str
    current_snapshot_id: int | None
    last_sequence_number: int | None
    columns: tuple[Column, ...]
    snapshots: tuple[Snapshot, ...]
    refs: tuple[Ref, ...]
    properties: Json
    source_url: str | None = None

    @property
    def current_snapshot(self) -> Snapshot | None:
        """The snapshot the table currently shows, or None for an empty table."""
        if self.current_snapshot_id is None:
            return None
        return self.snapshot(self.current_snapshot_id)

    def snapshot(self, snapshot_id: int) -> Snapshot:
        """Return the snapshot with ``snapshot_id``.

        Raises:
            MetadataError: No snapshot has that id.
        """
        for snap in self.snapshots:
            if snap.snapshot_id == snapshot_id:
                return snap
        raise MetadataError(f"the table has no snapshot {snapshot_id}")

    @property
    def geometry_columns(self) -> tuple[Column, ...]:
        """The geometry and geography columns, in schema order."""
        return tuple(column for column in self.columns if column.is_geometry)

    @property
    def tags(self) -> tuple[Ref, ...]:
        """The tag refs, leaving branches out."""
        return tuple(ref for ref in self.refs if ref.type == "tag")

    def tags_of(self, snapshot_id: int) -> tuple[str, ...]:
        """The names of the tags that point at ``snapshot_id``."""
        return tuple(ref.name for ref in self.tags if ref.snapshot_id == snapshot_id)

    @property
    def identifier_field_ids(self) -> tuple[int, ...]:
        """The schema's row-identity field ids, for diffing; often empty."""
        return self._identifier_ids

    _identifier_ids: tuple[int, ...] = ()


def parse(document: Json, source_url: str | None = None) -> TableMetadata:
    """Read a parsed metadata.json ``document`` into a :class:`TableMetadata`.

    Args:
        document: The JSON document, already parsed into a dict.
        source_url: Where the document came from, kept for later fetches.

    Raises:
        MetadataError: The document is not an Iceberg table metadata document,
            or names no readable schema.
    """
    if "format-version" not in document or "table-uuid" not in document:
        raise MetadataError("not an Iceberg table metadata document")
    schema = _current_schema(document)
    identifier_ids = tuple(schema.get("identifier-field-ids", ()))
    columns = tuple(
        Column(
            field_id=int(f["id"]),
            name=str(f["name"]),
            type=f["type"],
            required=bool(f.get("required", False)),
        )
        for f in schema.get("fields", ())
    )
    snapshots = tuple(
        Snapshot(
            snapshot_id=int(s["snapshot-id"]),
            timestamp_ms=int(s["timestamp-ms"]),
            manifest_list=str(s["manifest-list"]),
            sequence_number=_maybe_int(s.get("sequence-number")),
            schema_id=_maybe_int(s.get("schema-id")),
            parent_snapshot_id=_maybe_int(s.get("parent-snapshot-id")),
            summary=dict(s.get("summary", {})),
        )
        for s in document.get("snapshots", ())
    )
    refs = tuple(
        Ref(name=name, snapshot_id=int(r["snapshot-id"]), type=str(r.get("type", "branch")))
        for name, r in document.get("refs", {}).items()
    )
    table = TableMetadata(
        format_version=int(document["format-version"]),
        table_uuid=str(document["table-uuid"]),
        location=str(document.get("location", "")),
        current_snapshot_id=_maybe_int(document.get("current-snapshot-id")),
        last_sequence_number=_maybe_int(document.get("last-sequence-number")),
        columns=columns,
        snapshots=snapshots,
        refs=refs,
        properties=dict(document.get("properties", {})),
        source_url=source_url,
    )
    object.__setattr__(table, "_identifier_ids", identifier_ids)
    return table


def _current_schema(document: Json) -> Json:
    """Return the schema the table currently uses."""
    schemas: list[Json] | None = document.get("schemas")
    if schemas:
        wanted = document.get("current-schema-id")
        for schema in schemas:
            if schema.get("schema-id") == wanted:
                return schema
        if wanted is None:
            return schemas[-1]
        raise MetadataError(f"the document names schema {wanted} but does not hold it")
    single: Json | None = document.get("schema")  # format-version 1 wrote a single schema
    if single:
        return single
    raise MetadataError("the document holds no schema")


def _maybe_int(value: Any) -> int | None:
    return None if value is None else int(value)
