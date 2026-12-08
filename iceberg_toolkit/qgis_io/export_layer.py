"""Export a QGIS vector layer as a static Iceberg v3 table on disk.

The layer is saved to a temporary GeoPackage first (whatever its
provider was), then one COPY through the Runner writes the table, and
the written metadata.json is parsed back with core/metadata.py as the
verification step.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..core import export, metadata, query

if TYPE_CHECKING:
    from .runner import Runner


@dataclass(frozen=True)
class Exported:
    """What an export produced."""

    output_dir: str
    table: metadata.TableMetadata
    row_count: int | None


@dataclass(frozen=True)
class SavedGpkg:
    """The temporary GeoPackage a layer was saved to."""

    path: str
    layer_name: str


def save_to_gpkg(layer: Any, folder: Path) -> SavedGpkg:
    """Write ``layer`` to a GeoPackage under ``folder``.

    Runs on the GUI thread (QgsVectorFileWriter wants the layer there);
    the COPY that follows runs in a task.
    """
    from qgis.core import QgsCoordinateTransformContext, QgsVectorFileWriter

    layer_name = "export"
    path = folder / f"export-{uuid.uuid4().hex[:8]}.gpkg"
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = layer_name
    error, message, *_ = QgsVectorFileWriter.writeAsVectorFormatV3(
        layer, str(path), QgsCoordinateTransformContext(), options
    )
    if error != QgsVectorFileWriter.WriterError.NoError:
        raise export.ExportError(message or f"could not save {layer.name()} to GeoPackage")
    return SavedGpkg(str(path), layer_name)


def run(
    runner: Runner,
    saved: SavedGpkg,
    output_dir: str,
    *,
    overwrite: bool = False,
    codec: str = export.DEFAULT_CODEC,
) -> Exported:
    """Write the table and read its metadata back. Runs off the GUI thread."""
    target = export.require_writable_target(output_dir, overwrite=overwrite)
    statements = list(query.session_setup_sql())
    copy = export.copy_iceberg_sql(saved.path, saved.layer_name, str(target), codec)
    if target.exists():
        # Checked above: it is an Iceberg table or empty, and overwrite is
        # set. DuckDB's COPY wants the directory gone.
        shutil.rmtree(target)
    statements.append(copy)
    runner.run(statements)
    written = export.written_metadata_path(str(target))
    table = metadata.parse(json.loads(written.read_text()), source_url=written.as_uri())
    head = next(
        (snap for snap in table.snapshots if snap.snapshot_id == table.current_snapshot_id),
        None,
    )
    return Exported(str(target), table, head.total_records if head else None)


def scratch_gpkg_folder() -> Path:
    """A folder for the temporary GeoPackage, cleaned by the caller."""
    return Path(tempfile.mkdtemp(prefix="iceberg-export-"))
