"""Iceberg Toolkit: read, export, and version-edit Apache Iceberg geospatial tables."""

from __future__ import annotations

from typing import Any


def classFactory(iface: Any) -> Any:  # noqa: N802 - QGIS calls this name
    """Return the plugin instance. QGIS calls this when it loads the plugin."""
    from .plugin import IcebergToolkitPlugin

    return IcebergToolkitPlugin(iface)
