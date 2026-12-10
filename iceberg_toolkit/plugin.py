"""The plugin object QGIS drives: menu wiring, project restore, teardown."""

from __future__ import annotations

from typing import Any

from .core.errors import IcebergToolkitError
from .core.i18n import _


class IcebergToolkitPlugin:
    """Wires the toolkit into QGIS menus and tears it down on unload."""

    def __init__(self, iface: Any) -> None:
        self.iface = iface
        self.action: Any = None
        self.history_action: Any = None
        self.export_action: Any = None
        self.context_action: Any = None
        self.reload_action: Any = None
        self._dialog: Any = None
        self._history: Any = None
        self._export: Any = None
        self._browser_provider: Any = None
        self._settings_factory: Any = None
        self._source_select: Any = None
        self._drop_handler: Any = None

    def initGui(self) -> None:
        """Add the plugin's menu entries. QGIS calls this on load."""
        from pathlib import Path

        from qgis.PyQt.QtGui import QIcon
        from qgis.PyQt.QtWidgets import QAction

        icon = QIcon(str(Path(__file__).parent / "icon.svg"))
        self.action = QAction(icon, _("Add Iceberg Data…"), self.iface.mainWindow())
        self.action.triggered.connect(self._open)
        self.iface.addPluginToMenu(_("Iceberg Toolkit"), self.action)
        self.iface.addToolBarIcon(self.action)
        self.history_action = QAction(_("Snapshot History"), self.iface.mainWindow())
        self.history_action.triggered.connect(self._open_history)
        self.iface.addPluginToMenu(_("Iceberg Toolkit"), self.history_action)
        self.export_action = QAction(_("Export Layer to Iceberg…"), self.iface.mainWindow())
        self.export_action.triggered.connect(self._open_export)
        self.iface.addPluginToMenu(_("Iceberg Toolkit"), self.export_action)
        self.context_action = QAction(_("Save as Iceberg Table…"), self.iface.mainWindow())
        self.context_action.triggered.connect(self._open_export_for_current)
        self.reload_action = QAction(
            _("Refresh Working Copy at Current Map View"), self.iface.mainWindow()
        )
        self.reload_action.setToolTip(
            _("Copy this table again, keeping only what the map view holds")
        )
        self.reload_action.triggered.connect(self._reload_current)
        self.iface.layerTreeView().contextMenuAboutToShow.connect(self._extend_context_menu)
        from qgis.core import QgsApplication

        from .gui.browser import IcebergDataItemProvider

        self._browser_provider = IcebergDataItemProvider()
        QgsApplication.dataItemProviderRegistry().addProvider(self._browser_provider)
        from contextlib import suppress

        from qgis.gui import QgsGui

        from .gui.source_select import IcebergSourceSelectProvider

        # The Data Source Manager picks up a provider registered after it
        # was built, so Iceberg appears as a tab beside PostgreSQL even
        # though the plugin loads later. A failure here costs the tab and
        # nothing else: the toolbar button hosts the same widget.
        self._source_select = IcebergSourceSelectProvider()
        with suppress(Exception):
            QgsGui.sourceSelectProviderRegistry().addProvider(self._source_select)
        from .gui.settings_page import SettingsPageFactory

        self._settings_factory = SettingsPageFactory()
        self.iface.registerOptionsWidgetFactory(self._settings_factory)
        from .gui.drop import IcebergDropHandler

        self._drop_handler = IcebergDropHandler(self._open_with_url)
        self.iface.registerCustomDropHandler(self._drop_handler)
        self.iface.projectRead.connect(self._restore_lost)

    def unload(self) -> None:
        """Remove everything initGui added. QGIS calls this on unload."""
        from contextlib import suppress

        with suppress(TypeError, RuntimeError):
            self.iface.projectRead.disconnect(self._restore_lost)
        self._unload_registries()
        if self.action is not None:
            self.iface.removeToolBarIcon(self.action)
        for action in (self.action, self.history_action, self.export_action):
            if action is not None:
                self.iface.removePluginMenu(_("Iceberg Toolkit"), action)
                action.deleteLater()
        for action in (self.context_action, self.reload_action):
            if action is not None:
                action.deleteLater()
        self.reload_action = None
        self.action = None
        self.history_action = None
        self.export_action = None
        self.context_action = None
        if self._dialog is not None:
            self._dialog.dialog.deleteLater()
            self._dialog = None
        if self._history is not None:
            self._history.unload()
            self._history = None
        if self._export is not None:
            self._export.dialog.deleteLater()
            self._export = None

    def _unload_registries(self) -> None:
        """Take back the drop handler, options page, and Browser provider."""
        from contextlib import suppress

        if self._drop_handler is not None:
            self.iface.unregisterCustomDropHandler(self._drop_handler)
            self._drop_handler = None
        if self._settings_factory is not None:
            self.iface.unregisterOptionsWidgetFactory(self._settings_factory)
            self._settings_factory = None
        with suppress(TypeError, RuntimeError):
            self.iface.layerTreeView().contextMenuAboutToShow.disconnect(self._extend_context_menu)
        if self._browser_provider is not None:
            from qgis.core import QgsApplication

            # removeProvider() deletes the provider it is handed.
            QgsApplication.dataItemProviderRegistry().removeProvider(self._browser_provider)
            self._browser_provider = None

    def _open(self) -> None:
        """Open the add-table dialog."""
        from .gui.add_dialog import AddDataDialog

        if self._dialog is None:
            self._dialog = AddDataDialog(self.iface)
        self._dialog.show()

    def _open_with_url(self, url: str) -> None:
        """Open the add dialog prefilled with a dropped link."""
        from .gui.add_dialog import AddDataDialog

        if self._dialog is None:
            self._dialog = AddDataDialog(self.iface)
        self._dialog.show_with_url(url)

    def _open_export(self) -> None:
        """Open the export dialog."""
        from .gui.export_dialog import ExportDialog

        if self._export is None:
            self._export = ExportDialog(self.iface)
        self._export.show()

    def _open_export_for_current(self) -> None:
        """Open the export dialog on the layer the context menu was opened for."""
        from .gui.export_dialog import ExportDialog

        if self._export is None:
            self._export = ExportDialog(self.iface)
        self._export.show_for_layer(self.iface.layerTreeView().currentLayer())

    def _extend_context_menu(self, menu: Any) -> None:
        """Slip our entries into a vector layer's context menu.

        Export goes into the built-in Export submenu, where saving a layer
        elsewhere belongs; reloading is not an export, so it sits at the
        top level, and only on layers this plugin made.
        """
        from qgis.core import QgsMapLayerType

        from .qgis_io import iceberg_layer

        layer = self.iface.layerTreeView().currentLayer()
        if layer is None or layer.type() != QgsMapLayerType.VectorLayer:
            return
        target = self._export_submenu(menu) or menu
        target.addAction(self.context_action)
        if iceberg_layer.is_ours(layer):
            menu.addAction(self.reload_action)

    @staticmethod
    def _export_submenu(menu: Any) -> Any:
        """Find the built-in Export submenu of the layer context menu."""
        from qgis.PyQt.QtCore import QCoreApplication

        titles = {
            "Export",
            QCoreApplication.translate("QgsAppLayerTreeViewMenuProvider", "Export"),
        }
        for action in menu.actions():
            submenu = action.menu()
            if submenu is not None and submenu.title().replace("&", "") in titles:
                return submenu
        return None

    def _reload_current(self) -> None:
        """Read the selected Iceberg layer again, scoped to the map view."""
        from qgis.core import Qgis

        from .core import scope
        from .qgis_io import duckdb_env, iceberg_layer, tasks
        from .qgis_io.canvas import canvas_bbox
        from .qgis_io.runner import Runner

        layer = self.iface.layerTreeView().currentLayer()
        if layer is None or not iceberg_layer.is_ours(layer):
            return
        bar = self.iface.messageBar()
        try:
            backend = duckdb_env.probe()
        except IcebergToolkitError as error:
            bar.pushMessage(_("Iceberg Toolkit"), str(error), level=Qgis.MessageLevel.Warning)
            return
        saved = iceberg_layer.saved_layer(layer)
        view = canvas_bbox(self.iface)
        runner = Runner(backend)
        layer_id = layer.id()

        def work() -> tuple[iceberg_layer.Materialized, scope.Plan]:
            return iceberg_layer.reload_at(runner, saved, view, None)

        def done(task: Any) -> None:
            from qgis.core import QgsProject

            if task.error is not None:
                bar.pushMessage(
                    _("Iceberg Toolkit"),
                    _("Could not reload: {error}").format(error=task.error),
                    level=Qgis.MessageLevel.Warning,
                )
                return
            target = QgsProject.instance().mapLayer(layer_id)
            if target is None:
                return  # the user removed it while the read was running
            made, plan = task.result
            iceberg_layer.reopen(target, made)
            count = target.featureCount()
            bar.pushMessage(
                _("Iceberg Toolkit"),
                _("{name}: {outcome}").format(
                    name=target.name(), outcome=scope.outcome(plan, count)
                ),
                level=(
                    Qgis.MessageLevel.Warning
                    if count >= scope.DEFAULT_LIMIT
                    else Qgis.MessageLevel.Success
                ),
            )

        task = tasks.make_task(_("Iceberg: reload at map view"), work)
        task.on_cancel = runner.cancel
        tasks.submit(task, done)

    def _open_history(self) -> None:
        """Open the snapshot history dock."""
        from .gui.history_dock import HistoryDock

        if self._history is None:
            self._history = HistoryDock(self.iface)
        self._history.show()

    # -- project restore ---------------------------------------------------

    def _restore_lost(self) -> None:
        """Re-materialize our layers whose scratch GeoPackage is gone."""
        from qgis.core import Qgis, QgsProject

        from .qgis_io import duckdb_env, iceberg_layer, tasks
        from .qgis_io.runner import Runner

        lost = [
            (layer_id, iceberg_layer.saved_layer(layer))
            for layer_id, layer in QgsProject.instance().mapLayers().items()
            if iceberg_layer.needs_restore(layer)
        ]
        if not lost:
            return
        try:
            backend = duckdb_env.probe()
        except IcebergToolkitError as error:
            self.iface.messageBar().pushMessage(
                _("Iceberg Toolkit"),
                _("{count} Iceberg layer(s) need re-materializing, but: {error}").format(
                    count=len(lost), error=error
                ),
                level=Qgis.MessageLevel.Warning,
            )
            return
        runner = Runner(backend)

        def work() -> list[tuple[str, iceberg_layer.Materialized]]:
            return [(layer_id, iceberg_layer.restore(runner, saved)) for layer_id, saved in lost]

        def done(task: Any) -> None:
            if task.error is not None:
                self.iface.messageBar().pushMessage(
                    _("Iceberg Toolkit"),
                    _("Could not restore Iceberg layers: {error}").format(error=task.error),
                    level=Qgis.MessageLevel.Warning,
                )
                return
            project = QgsProject.instance()
            for layer_id, made in task.result:
                layer = project.mapLayer(layer_id)
                if layer is not None:
                    iceberg_layer.reopen(layer, made)
            self.iface.messageBar().pushMessage(
                _("Iceberg Toolkit"),
                _("Restored {count} Iceberg layer(s) from their tables.").format(
                    count=len(task.result)
                ),
                level=Qgis.MessageLevel.Success,
            )

        task = tasks.make_task(_("Iceberg: restore layers"), work)
        task.on_cancel = runner.cancel
        tasks.submit(task, done)
