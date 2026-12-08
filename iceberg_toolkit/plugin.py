"""The plugin object QGIS drives: menu wiring and teardown."""

from __future__ import annotations

from typing import Any

from .core.i18n import _


class IcebergToolkitPlugin:
    """Wires the toolkit into QGIS menus and tears it down on unload."""

    def __init__(self, iface: Any) -> None:
        self.iface = iface
        self.action: Any = None
        self._dialog: Any = None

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
        if self._dialog is not None:
            self._dialog.dialog.deleteLater()
            self._dialog = None

    def _open(self) -> None:
        """Open the add-table dialog."""
        from .gui.add_dialog import AddTableDialog

        if self._dialog is None:
            self._dialog = AddTableDialog(self.iface)
        self._dialog.show()
