"""The plugin object QGIS drives: menu wiring and teardown."""

from __future__ import annotations

from typing import Any

from .core.i18n import _


class IcebergToolkitPlugin:
    """Wires the toolkit into QGIS menus and tears it down on unload."""

    def __init__(self, iface: Any) -> None:
        self.iface = iface
        self.action: Any = None

    def initGui(self) -> None:
        """Add the plugin's menu entry. QGIS calls this on load."""
        from qgis.PyQt.QtWidgets import QAction

        self.action = QAction(_("Add Iceberg Table…"), self.iface.mainWindow())
        self.action.triggered.connect(self._open)
        self.iface.addPluginToMenu(_("Iceberg Toolkit"), self.action)

    def unload(self) -> None:
        """Remove everything initGui added. QGIS calls this on unload."""
        if self.action is not None:
            self.iface.removePluginMenu(_("Iceberg Toolkit"), self.action)
            self.action.deleteLater()
            self.action = None

    def _open(self) -> None:
        """Open the add-table dialog (a placeholder until v0.1)."""
        from qgis.PyQt.QtWidgets import QMessageBox

        QMessageBox.information(
            self.iface.mainWindow(),
            _("Iceberg Toolkit"),
            _(
                "Reading Iceberg tables lands in v0.1. This build only "
                "proves the plugin loads and unloads cleanly."
            ),
        )
