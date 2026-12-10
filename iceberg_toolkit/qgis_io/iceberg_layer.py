"""Materialize an Iceberg table into a scratch GeoPackage and load it.

The pattern follows portolan-registry-qgis's parquet_layer.py: DuckDB
writes a local GeoPackage, QGIS opens it with the ogr provider, and the
layer's custom properties remember where it came from and what scope was
read. A saved project whose scratch copy is gone gets re-materialized
from those properties (:func:`needs_restore`, :func:`restore`,
:func:`reopen`).
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..core import metadata, query, scope
from ..core.errors import MetadataError
from . import network
from . import settings as settings_mod

if TYPE_CHECKING:
    from ..core.metadata import TableMetadata
    from .runner import Runner


@dataclass(frozen=True)
class Materialized:
    """What a finished materialization produced, and the scope it read."""

    gpkg_path: str
    layer_name: str
    metadata_url: str
    snapshot_id: int | None
    bbox: query.BBox | None = None
    limit: int | None = None
    srs: str | None = None
    title: str = ""


@dataclass(frozen=True)
class SavedLayer:
    """What a saved project keeps of a layer, read back from its properties."""

    metadata_url: str
    snapshot_id: int | None
    bbox: query.BBox | None
    limit: int | None
    srs: str | None
    title: str


def scratch_folder() -> Path:
    """The folder working copies live in, created on first use.

    The user may move it: these are ordinary GeoPackages, and worth
    reaching from other tools.
    """
    folder = Path(settings_mod.working_copy_dir())
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def safe_name(title: str) -> str:
    """A layer and file name made from ``title``."""
    name = re.sub(r"[^\w.-]+", "_", title).strip("_")
    return name or "iceberg_table"


def build_spec(
    table: TableMetadata,
    snapshot_id: int | None,
    bbox: query.BBox | None,
    limit: int | None,
) -> query.ScanSpec:
    """The scan spec for one materialization of ``table``.

    Columns GDAL cannot write into a GeoPackage — struct, list, and map
    columns such as a bbox covering — are excluded. A bbox is taken as
    lon/lat and reprojected into the table's own CRS by the SQL, so a
    canvas extent filters a projected table correctly.
    """
    excluded = tuple(
        column.name
        for column in table.columns
        if not isinstance(column.type, str) and not column.is_geometry
    )
    geometry = table.geometry_columns[0].name if table.geometry_columns else "geometry"
    source = table.source_url or ""
    columns = table.geometry_columns
    return query.ScanSpec(
        metadata_url=source,
        snapshot_id=snapshot_id,
        geometry_column=geometry,
        exclude_columns=excluded,
        bbox=bbox,
        bbox_crs=query.DEFAULT_BBOX_CRS,
        geometry_crs=columns[0].crs if columns else None,
        limit=limit,
    )


def count_in_bbox(runner: Runner, table: TableMetadata, bbox: query.BBox) -> int:
    """How many rows of ``table`` fall inside ``bbox``. Blocking: use a task.

    This is the one number that costs a real read — the whole-table count
    is arithmetic over the snapshot summary — so callers ask for it only
    when the user does.
    """
    spec = build_spec(table, snapshot_id=None, bbox=bbox, limit=None)
    rows = runner.run(list(query.session_setup_sql()), query.count_sql(spec))
    return int(rows[0][0]) if rows and rows[0] else 0


def srs_of(table: TableMetadata) -> str | None:
    """The CRS string GDAL records for the table, such as "EPSG:4326"."""
    if not table.geometry_columns:
        return None
    crs = table.geometry_columns[0].crs
    if crs is None or crs.upper() == "OGC:CRS84":
        return "EPSG:4326"
    return crs


def materialize(runner: Runner, spec: query.ScanSpec, title: str, srs: str | None) -> Materialized:
    """Run the scan on ``runner`` and write the scratch GeoPackage.

    Blocking; run it inside a task. Cancellation goes through
    ``runner.cancel()``.
    """
    layer_name = safe_name(title)
    gpkg_path = scratch_folder() / f"{layer_name}-{uuid.uuid4().hex[:8]}.gpkg"
    statements = list(query.session_setup_sql())
    statements.append(query.copy_gpkg_sql(spec, str(gpkg_path), layer_name=layer_name, srs=srs))
    runner.run(statements)
    return Materialized(
        gpkg_path=str(gpkg_path),
        layer_name=layer_name,
        metadata_url=spec.metadata_url,
        snapshot_id=spec.snapshot_id,
        bbox=spec.bbox,
        limit=spec.limit,
        srs=srs,
        title=title,
    )


# -- scope round-trip (pure, so it tests headless) ------------------------


def scope_text(made: Materialized) -> str:
    """The SCOPE property value that lets :func:`restore` repeat this read."""
    box = made.bbox
    return json.dumps(
        {
            "bbox": [box.xmin, box.ymin, box.xmax, box.ymax] if box else None,
            "limit": made.limit,
            "srs": made.srs,
            "title": made.title or made.layer_name,
        }
    )


def saved_from_text(metadata_url: str, snapshot_text: str, scope: str) -> SavedLayer:
    """Rebuild a :class:`SavedLayer` from property text, tolerating old or odd values."""
    fields: dict[str, Any] = {}
    if scope:
        try:
            parsed = json.loads(scope)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            fields = parsed
    box = fields.get("bbox")
    bbox = (
        query.BBox(*(float(side) for side in box))
        if isinstance(box, list) and len(box) == 4
        else None
    )
    limit = fields.get("limit")
    srs = fields.get("srs")
    return SavedLayer(
        metadata_url=metadata_url,
        snapshot_id=int(snapshot_text) if snapshot_text.strip().isdigit() else None,
        bbox=bbox,
        limit=int(limit) if isinstance(limit, int) else None,
        srs=str(srs) if isinstance(srs, str) else None,
        title=str(fields.get("title") or ""),
    )


# -- loading and restoring ------------------------------------------------


def load(iface: Any, made: Materialized, *, read_only: bool = False) -> Any:
    """Add the materialized GeoPackage to the project and tag its origin."""
    from qgis.core import QgsProject, QgsVectorLayer

    source = f"{made.gpkg_path}|layername={made.layer_name}"
    layer = QgsVectorLayer(source, made.layer_name, "ogr")
    if read_only:
        layer.setReadOnly(True)
    _tag(layer, made)
    QgsProject.instance().addMapLayer(layer)
    _ = iface
    return layer


def _tag(layer: Any, made: Materialized) -> None:
    settings_mod.set_layer_property(layer, settings_mod.METADATA_URL, made.metadata_url)
    snapshot = str(made.snapshot_id) if made.snapshot_id is not None else ""
    settings_mod.set_layer_property(layer, settings_mod.SNAPSHOT_ID, snapshot)
    settings_mod.set_layer_property(layer, settings_mod.SCOPE, scope_text(made))


def saved_layer(layer: Any) -> SavedLayer:
    """What :func:`restore` needs, read from ``layer``'s custom properties."""
    return saved_from_text(
        settings_mod.layer_property(layer, settings_mod.METADATA_URL),
        settings_mod.layer_property(layer, settings_mod.SNAPSHOT_ID),
        settings_mod.layer_property(layer, settings_mod.SCOPE),
    )


def source_path(layer: Any) -> Path | None:
    """The file behind an ogr layer, or None."""
    from qgis.core import QgsProviderRegistry

    decoded = QgsProviderRegistry.instance().decodeUri("ogr", layer.source()).get("path")
    return Path(decoded) if decoded else None


def needs_restore(layer: Any) -> bool:
    """Whether ``layer`` is one of ours whose scratch GeoPackage is gone."""
    if not settings_mod.layer_property(layer, settings_mod.METADATA_URL):
        return False
    if getattr(layer, "providerType", lambda: "")() != "ogr":
        return False
    path = source_path(layer)
    return path is not None and not path.exists()


def _head(saved: SavedLayer) -> tuple[TableMetadata, int | None]:
    """``saved``'s table as it stands now, and the snapshot still to read."""
    document = network.fetch_json(saved.metadata_url)
    table = metadata.parse(document, source_url=saved.metadata_url)
    snapshot_id = saved.snapshot_id
    if snapshot_id is not None:
        try:
            table.snapshot(snapshot_id)
        except MetadataError:
            snapshot_id = None  # the pinned snapshot expired; read the head
    return table, snapshot_id


def restore(runner: Runner, saved: SavedLayer) -> Materialized:
    """Materialize a saved layer's scope again. Blocking; run inside a task."""
    table, snapshot_id = _head(saved)
    spec = build_spec(table, snapshot_id=snapshot_id, bbox=saved.bbox, limit=saved.limit)
    srs = saved.srs or srs_of(table)
    return materialize(runner, spec, saved.title or "iceberg_table", srs)


def is_ours(layer: Any) -> bool:
    """Whether ``layer`` came from this plugin and can be reloaded."""
    return bool(settings_mod.layer_property(layer, settings_mod.METADATA_URL))


def reload_at(
    runner: Runner, saved: SavedLayer, view: query.BBox | None, limit: int | None
) -> tuple[Materialized, scope.Plan]:
    """Read ``saved``'s table again, deciding the scope from its size.

    Unlike :func:`restore`, which repeats a saved scope exactly, this
    re-decides: a table that fits under ``limit`` comes back whole, a
    larger one comes back scoped to ``view``. Blocking; run inside a task.
    """
    table, snapshot_id = _head(saved)
    plan = scope.choose(table.row_count, has_view=view is not None, limit=limit)
    spec = build_spec(
        table,
        snapshot_id=snapshot_id,
        bbox=view if plan.use_view else None,
        limit=plan.effective_limit,
    )
    srs = saved.srs or srs_of(table)
    return materialize(runner, spec, saved.title or "iceberg_table", srs), plan


def reopen(layer: Any, made: Materialized) -> None:
    """Point a restored layer at its new copy. Call on the main thread."""
    layer.setDataSource(f"{made.gpkg_path}|layername={made.layer_name}", layer.name(), "ogr")
    _tag(layer, made)
    layer.triggerRepaint()
