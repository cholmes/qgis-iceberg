"""Materialize an Iceberg table into a scratch GeoPackage and load it.

The pattern follows portolan-registry-qgis's parquet_layer.py: DuckDB
writes a local GeoPackage, QGIS opens it with the ogr provider, and the
layer's custom properties remember where it came from. Project
save/restore lands in v0.2.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..core import query
from . import settings as settings_mod

if TYPE_CHECKING:
    from ..core.metadata import TableMetadata
    from .runner import Runner


@dataclass(frozen=True)
class Materialized:
    """What a finished materialization produced."""

    gpkg_path: str
    layer_name: str
    metadata_url: str
    snapshot_id: int | None


def scratch_folder() -> Path:
    """The folder scratch GeoPackages live in, created on first use."""
    from qgis.core import QgsApplication

    folder = Path(QgsApplication.qgisSettingsDirPath()) / "iceberg_toolkit" / "scratch"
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
    columns such as a bbox covering — are excluded.
    """
    excluded = tuple(
        column.name
        for column in table.columns
        if not isinstance(column.type, str) and not column.is_geometry
    )
    geometry = table.geometry_columns[0].name if table.geometry_columns else "geometry"
    source = table.source_url or ""
    return query.ScanSpec(
        metadata_url=source,
        snapshot_id=snapshot_id,
        geometry_column=geometry,
        exclude_columns=excluded,
        bbox=bbox,
        limit=limit,
    )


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
    )


def load(iface: Any, made: Materialized) -> Any:
    """Add the materialized GeoPackage to the project and tag its origin."""
    from qgis.core import QgsProject, QgsVectorLayer

    source = f"{made.gpkg_path}|layername={made.layer_name}"
    layer = QgsVectorLayer(source, made.layer_name, "ogr")
    settings_mod.set_layer_property(layer, settings_mod.METADATA_URL, made.metadata_url)
    if made.snapshot_id is not None:
        settings_mod.set_layer_property(layer, settings_mod.SNAPSHOT_ID, str(made.snapshot_id))
    settings_mod.set_layer_property(layer, settings_mod.SCOPE, json.dumps({"gpkg": made.gpkg_path}))
    QgsProject.instance().addMapLayer(layer)
    _ = iface
    return layer
