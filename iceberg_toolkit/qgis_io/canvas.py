"""The map canvas's extent, as the lon/lat rectangle a scan filters on.

Kept apart from the GUI so the Browser panel and the add dialog filter on
exactly the same rectangle. The rectangle leaves here in
:data:`~..core.query.DEFAULT_BBOX_CRS`; the SQL reprojects it into
whatever CRS the table's geometry column uses.
"""

from __future__ import annotations

from typing import Any

from ..core import query


def canvas_bbox(iface: Any) -> query.BBox | None:
    """The current map view as a lon/lat rectangle, or None when empty.

    An empty canvas - a fresh project with no layers - has a degenerate
    extent that would filter everything out, so it reads as "no filter".
    """
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject

    canvas = iface.mapCanvas()
    extent = canvas.extent()
    crs = canvas.mapSettings().destinationCrs()
    wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
    if crs != wgs84:
        transform = QgsCoordinateTransform(crs, wgs84, QgsProject.instance())
        extent = transform.transformBoundingBox(extent)
    if extent.isEmpty() or extent.width() <= 0 or extent.height() <= 0:
        return None
    return query.BBox(extent.xMinimum(), extent.yMinimum(), extent.xMaximum(), extent.yMaximum())
