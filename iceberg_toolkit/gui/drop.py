"""Dragging a metadata.json or STAC collection link onto QGIS.

A dropped local ``*.metadata.json`` file, or a dragged URL to one (or
to a ``collection.json``/``catalog.json``), opens the Add Iceberg
Table dialog prefilled - prefilled rather than loaded outright, so the
scope controls still stand between a drag and a 58-million-row table.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from qgis.gui import QgsCustomDropHandler

from ..core.catalog import looks_like_table_link

if TYPE_CHECKING:
    from collections.abc import Callable

    from qgis.PyQt.QtCore import QMimeData

__all__ = ["IcebergDropHandler"]  # i18n: skip


class IcebergDropHandler(QgsCustomDropHandler):
    """Opens the add dialog for dropped Iceberg table links."""

    def __init__(self, open_with_url: Callable[[str], None]) -> None:
        super().__init__()
        self._open_with_url = open_with_url

    def handleFileDrop(self, file: str | None) -> bool:
        """Accept a dropped local metadata.json or STAC document."""
        if not file or not looks_like_table_link(file):
            return False
        self._open_with_url(file)
        return True

    def canHandleMimeData(self, data: QMimeData | None) -> bool:
        """Accept dragged URLs and text that look like a table link."""
        return self._dropped_link(data) != ""

    def handleMimeDataV2(self, data: QMimeData | None) -> bool:
        """Open the dialog for the dragged link."""
        link = self._dropped_link(data)
        if not link:
            return False
        self._open_with_url(link)
        return True

    def _dropped_link(self, data: QMimeData | None) -> str:
        if data is None:
            return ""
        for url in data.urls():
            text = url.toString()
            if looks_like_table_link(text):
                return text
        text = data.text().strip()
        if looks_like_table_link(text):
            return text
        return ""
