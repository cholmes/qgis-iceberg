"""Run a two-snapshot diff and load its result as styled layers.

The diff writes up to three GeoPackages into the scratch folder — added,
removed, changed — and loads the non-empty ones into one layer group,
green/red/yellow. The changed layer shows the new version of each row.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..core import diff, query
from ..core.i18n import _
from . import iceberg_layer

if TYPE_CHECKING:
    from .runner import Runner

COLORS = {
    diff.ADDED: "#2e7d32",  # green
    diff.REMOVED: "#c62828",  # red
    diff.CHANGED: "#f9a825",  # yellow
}


@dataclass(frozen=True)
class DiffResult:
    """What a finished diff produced."""

    added: int
    removed: int
    changed: int
    # status -> path of the GeoPackage holding those rows (non-empty only).
    gpkg_paths: dict[str, str]
    title: str

    @property
    def total(self) -> int:
        """How many rows differ in all."""
        return self.added + self.removed + self.changed


def run(runner: Runner, spec: diff.DiffSpec, srs: str | None, title: str) -> DiffResult:
    """Count the diff, then write each non-empty status to a GeoPackage.

    Blocking; run inside a task. Cancellation goes through ``runner.cancel()``.
    """
    setup = list(query.session_setup_sql())
    (counts,) = runner.run(setup, diff.summary_sql(spec))
    added, removed, changed = (int(count) for count in counts)
    selects = {
        diff.ADDED: (added, diff.added_sql(spec)),
        diff.REMOVED: (removed, diff.removed_sql(spec)),
        diff.CHANGED: (changed, diff.changed_sql(spec)),
    }
    folder = iceberg_layer.scratch_folder()
    stem = f"{iceberg_layer.safe_name(title)}-{uuid.uuid4().hex[:8]}"
    paths: dict[str, str] = {}
    statements = list(setup)
    for status, (count, select) in selects.items():
        if not count:
            continue
        path = str(folder / f"{stem}-{status}.gpkg")
        statements.append(diff.copy_diff_gpkg_sql(select, path, layer_name=status, srs=srs))
        paths[status] = path
    if paths:
        runner.run(statements)
    return DiffResult(added=added, removed=removed, changed=changed, gpkg_paths=paths, title=title)


def load(result: DiffResult) -> list[Any]:
    """Add the diff's layers to the project in one group. Call on the main thread."""
    from qgis.core import QgsProject, QgsVectorLayer

    project = QgsProject.instance()
    group = project.layerTreeRoot().insertGroup(0, result.title)
    layers = []
    labels = {
        diff.ADDED: _("added ({count})").format(count=result.added),
        diff.REMOVED: _("removed ({count})").format(count=result.removed),
        diff.CHANGED: _("changed ({count})").format(count=result.changed),
    }
    for status in (diff.ADDED, diff.CHANGED, diff.REMOVED):
        path = result.gpkg_paths.get(status)
        if path is None:
            continue
        layer = QgsVectorLayer(f"{path}|layername={status}", labels[status], "ogr")
        if not layer.isValid():
            continue
        _paint(layer, COLORS[status])
        layer.setReadOnly(True)
        project.addMapLayer(layer, False)
        group.addLayer(layer)
        layers.append(layer)
    return layers


def _paint(layer: Any, color: str) -> None:
    from qgis.core import QgsSingleSymbolRenderer, QgsSymbol
    from qgis.PyQt.QtGui import QColor

    symbol = QgsSymbol.defaultSymbol(layer.geometryType())
    if symbol is None:
        return
    symbol.setColor(QColor(color))
    layer.setRenderer(QgsSingleSymbolRenderer(symbol))
