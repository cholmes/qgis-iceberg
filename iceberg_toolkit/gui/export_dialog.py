"""The Export to Iceberg dialog: a QGIS vector layer in, a v3 table out."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from ..core import export
from ..core.errors import IcebergToolkitError
from ..core.i18n import _
from ..qgis_io import duckdb_env, export_layer, tasks
from ..qgis_io.runner import Runner


class ExportDialog:
    """Collects the layer and target, then writes in the background."""

    def __init__(self, iface: Any) -> None:
        from qgis.gui import QgsFileWidget, QgsMapLayerComboBox
        from qgis.PyQt.QtWidgets import (
            QCheckBox,
            QComboBox,
            QDialog,
            QFormLayout,
            QHBoxLayout,
            QLabel,
            QPushButton,
            QVBoxLayout,
        )

        self.iface = iface
        self.dialog = QDialog(iface.mainWindow())
        self.dialog.setWindowTitle(_("Export Layer to Iceberg"))
        self.dialog.setMinimumWidth(520)
        column = QVBoxLayout(self.dialog)
        form = QFormLayout()

        self.layer_box = QgsMapLayerComboBox()
        from qgis.core import Qgis

        self.layer_box.setFilters(Qgis.LayerFilter.VectorLayer)
        form.addRow(_("Layer"), self.layer_box)

        self.dir_widget = QgsFileWidget()
        self.dir_widget.setStorageMode(QgsFileWidget.StorageMode.GetDirectory)
        form.addRow(_("Table folder"), self.dir_widget)

        self.overwrite_box = QCheckBox(_("Overwrite an existing table there"))
        form.addRow(self.overwrite_box)

        self.codec_box = QComboBox()
        self.codec_box.addItems(list(export.CODECS))
        self.codec_box.setCurrentText(export.DEFAULT_CODEC)
        form.addRow(_("Compression"), self.codec_box)
        column.addLayout(form)

        self.info = QLabel(_("The layer is written as a static Iceberg v3 table."))
        self.info.setWordWrap(True)
        column.addWidget(self.info)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.export_button = QPushButton(_("Export"))
        self.export_button.setDefault(True)
        self.export_button.clicked.connect(self._export)
        buttons.addWidget(self.export_button)
        close_button = QPushButton(_("Close"))
        close_button.clicked.connect(self.dialog.reject)
        buttons.addWidget(close_button)
        column.addLayout(buttons)

    def show(self) -> None:
        """Open the dialog on the active layer."""
        self.show_for_layer(self.iface.activeLayer())

    def show_for_layer(self, layer: Any) -> None:
        """Open the dialog with the given layer preselected."""
        if layer is not None:
            self.layer_box.setLayer(layer)
        self.dialog.show()
        self.dialog.raise_()

    def _say(self, message: str) -> None:
        self.info.setText(message)
        self.dialog.adjustSize()

    def _export(self) -> None:
        layer = self.layer_box.currentLayer()
        if layer is None:
            self._say(_("Pick a vector layer first."))
            return
        output_dir = self.dir_widget.filePath().strip()
        overwrite = self.overwrite_box.isChecked()
        codec = self.codec_box.currentText()
        try:
            export.require_writable_target(output_dir, overwrite=overwrite)
            backend = duckdb_env.probe()
        except IcebergToolkitError as error:
            self._say(str(error))
            return
        folder = export_layer.scratch_gpkg_folder()
        try:
            saved = export_layer.save_to_gpkg(layer, folder)
        except IcebergToolkitError as error:
            shutil.rmtree(folder, ignore_errors=True)
            self._say(str(error))
            return
        runner = Runner(backend)
        self.export_button.setEnabled(False)
        self._say(_("Writing {name} as an Iceberg table…").format(name=layer.name()))

        def work() -> export_layer.Exported:
            try:
                return export_layer.run(runner, saved, output_dir, overwrite=overwrite, codec=codec)
            finally:
                shutil.rmtree(Path(folder), ignore_errors=True)

        task = tasks.make_task(_("Iceberg: export layer"), work)
        task.on_cancel = runner.cancel
        tasks.submit(task, self._done)

    def _done(self, task: Any) -> None:
        self.export_button.setEnabled(True)
        if task.error is not None:
            self._say(_("Export failed: {error}").format(error=task.error))
            return
        made: export_layer.Exported = task.result
        rows = (
            "" if made.row_count is None else _(" with {count:,} rows").format(count=made.row_count)
        )
        self._say(
            _(
                "Wrote the table to {path}{rows}. Any Iceberg reader can open it; "
                "add it back with its metadata.json to check."
            ).format(path=made.output_dir, rows=rows)
        )
        self._offer_to_register(made)

    def _offer_to_register(self, made: Any) -> None:
        """Ask whether the new table should go into My Catalog.

        A table nobody can find is only half exported, and the user's own
        catalog is exactly the list of tables they care about. Offered
        rather than assumed, because an export is sometimes a one-off
        handoff to somebody else.
        """
        from qgis.PyQt.QtWidgets import QMessageBox

        from ..core.errors import IcebergToolkitError
        from ..qgis_io import localcat_store, registry

        location = made.table.source_url or ""
        if not location:
            return
        name = Path(made.output_dir).name
        answer = QMessageBox.question(
            self.dialog,
            _("Add to My Catalog"),
            _(
                "Record <b>{name}</b> in My Catalog, so it is listed in the "
                "Browser and in Add Iceberg Data?"
            ).format(name=name),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            localcat_store.register(
                registry.ensure_local_catalog(),
                ("exports",),
                name,
                location,
                # Ours: we just wrote it, so a later commit may land here.
                reference=False,
            )
        except IcebergToolkitError as error:
            self._say(_("Could not add it to My Catalog: {error}").format(error=error))
