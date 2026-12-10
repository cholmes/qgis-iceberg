"""The standalone Add Iceberg Data window.

A thin host. Everything in it is :class:`..gui.source_select.
IcebergSourceSelect`, the same widget QGIS shows as a Data Source
Manager tab, so the toolbar button and the manager cannot drift apart.
"""

from __future__ import annotations

from typing import Any

from ..core.i18n import _
from .source_select import IcebergSourceSelect


class AddDataDialog:
    """Holds the panel in a window of its own, for the toolbar button."""

    def __init__(self, iface: Any) -> None:
        from qgis.core import QgsProviderRegistry
        from qgis.PyQt.QtCore import Qt
        from qgis.PyQt.QtWidgets import QDialog, QPushButton, QVBoxLayout

        self.iface = iface
        self.dialog = QDialog(iface.mainWindow())
        self.dialog.setWindowTitle(_("Add Iceberg Data"))
        layout = QVBoxLayout(self.dialog)
        self.panel = IcebergSourceSelect(
            self.dialog,
            Qt.WindowType.Widget,
            QgsProviderRegistry.WidgetMode.Standalone,
        )
        layout.addWidget(self.panel)
        close = QPushButton(_("Close"))
        close.clicked.connect(self.dialog.reject)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        self.dialog.setMinimumWidth(660)

    def show(self) -> None:
        """Show the window, re-reading the catalogs first."""
        self.panel.refresh()
        self.dialog.show()
        self.dialog.raise_()

    def show_with_url(self, url: str) -> None:
        """Show the window with ``url`` already in the URL tab."""
        self.panel.show_with_url(url)
        self.dialog.show()
        self.dialog.raise_()
