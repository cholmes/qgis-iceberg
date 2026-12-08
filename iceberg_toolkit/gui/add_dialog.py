"""The Add Iceberg Table dialog: URL in, scoped GeoPackage layer out."""

from __future__ import annotations

from typing import Any

from ..core import catalog, metadata, query
from ..core.errors import IcebergToolkitError
from ..core.i18n import _
from ..qgis_io import duckdb_env, duckdb_install, iceberg_layer, network, tasks
from ..qgis_io.runner import Runner


class AddTableDialog:
    """Collects a URL and scope, then loads the table in the background.

    Built in code rather than a .ui file so the whole flow reads in one
    place while it is small.
    """

    def __init__(self, iface: Any) -> None:
        from qgis.PyQt.QtWidgets import (
            QCheckBox,
            QDialog,
            QDialogButtonBox,
            QFormLayout,
            QLabel,
            QLineEdit,
            QSpinBox,
        )

        self.iface = iface
        self.table: metadata.TableMetadata | None = None
        self.title = ""
        self.dialog = QDialog(iface.mainWindow())
        self.dialog.setWindowTitle(_("Add Iceberg Table"))
        form = QFormLayout(self.dialog)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText(
            _("metadata.json URL, or a STAC collection that names one")
        )
        self.url_edit.setMinimumWidth(480)
        form.addRow(_("Table URL"), self.url_edit)
        self.info = QLabel(_("Enter a URL and choose Add."))
        self.info.setWordWrap(True)
        form.addRow(self.info)
        self.canvas_only = QCheckBox(_("Only the current map view"))
        form.addRow(self.canvas_only)
        self.limit_box = QSpinBox()
        self.limit_box.setRange(0, 100_000_000)
        self.limit_box.setValue(500_000)
        self.limit_box.setSpecialValueText(_("no limit"))
        form.addRow(_("Row limit"), self.limit_box)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(_("Add"))
        buttons.accepted.connect(self._add)
        buttons.rejected.connect(self.dialog.reject)
        self.install_button = buttons.addButton(
            _("Install DuckDB"), QDialogButtonBox.ButtonRole.ActionRole
        )
        self.install_button.clicked.connect(self._install)
        self.install_button.hide()
        form.addRow(buttons)
        self.buttons = buttons

    def show(self) -> None:
        """Open the dialog."""
        self.dialog.show()
        self.dialog.raise_()

    def _say(self, message: str) -> None:
        """Show ``message`` and grow the dialog to fit it.

        A word-wrapped label set after the dialog has sized itself does
        not make the dialog taller on its own; long error messages were
        clipped without the adjustSize.
        """
        self.info.setText(message)
        self.dialog.adjustSize()

    # -- the add flow ----------------------------------------------------

    def _add(self) -> None:
        url = self.url_edit.text().strip()
        if not url:
            self._say(_("Enter a URL first."))
            return
        try:
            backend = duckdb_env.probe()
        except IcebergToolkitError as error:
            self.install_button.show()
            self._say(str(error))
            return
        self.install_button.hide()
        self._set_busy(True, _("Reading table metadata…"))
        bbox = self._canvas_bbox() if self.canvas_only.isChecked() else None
        limit = self.limit_box.value() or None
        runner = Runner(backend)

        def work() -> iceberg_layer.Materialized:
            table, title = _resolve_table(url)
            spec = iceberg_layer.build_spec(table, snapshot_id=None, bbox=bbox, limit=limit)
            return iceberg_layer.materialize(runner, spec, title, iceberg_layer.srs_of(table))

        task = tasks.make_task(_("Iceberg: load table"), work)
        task.on_cancel = runner.cancel
        tasks.submit(task, self._done)

    def _install(self) -> None:
        self.install_button.setEnabled(False)
        self._set_busy(True, _("Installing DuckDB… this can take a minute."))
        holder: dict[str, Any] = {}

        def work() -> tuple[duckdb_env.Backend, str]:
            def report(fraction: float) -> None:
                holder["task"].setProgress(fraction * 100)

            return duckdb_install.install(duckdb_install.managed_dir(), progress=report)

        task = tasks.make_task(_("Iceberg: install DuckDB"), work)
        holder["task"] = task
        tasks.submit(task, self._install_done)

    def _install_done(self, task: Any) -> None:
        self._set_busy(False, "")
        self.install_button.setEnabled(True)
        if task.error is not None:
            self._say(_("Install failed: {error}").format(error=task.error))
            return
        backend, notes = task.result
        self.install_button.hide()
        version = ".".join(str(part) for part in backend.version)
        self._say((notes or "") + _("DuckDB {version} is ready.").format(version=version))
        if self.url_edit.text().strip():
            self._add()

    def _done(self, task: Any) -> None:
        self._set_busy(False, "")
        if task.error is not None:
            self._say(_("Could not load the table: {error}").format(error=task.error))
            return
        layer = iceberg_layer.load(self.iface, task.result)
        self._say(
            _("Added {name} with {count} features.").format(
                name=layer.name(), count=layer.featureCount()
            )
        )

    def _set_busy(self, busy: bool, message: str) -> None:  # noqa: FBT001
        from qgis.PyQt.QtWidgets import QDialogButtonBox

        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(not busy)
        if message:
            self._say(message)

    def _canvas_bbox(self) -> query.BBox | None:
        from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject

        canvas = self.iface.mapCanvas()
        extent = canvas.extent()
        crs = canvas.mapSettings().destinationCrs()
        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        if crs != wgs84:
            transform = QgsCoordinateTransform(crs, wgs84, QgsProject.instance())
            extent = transform.transformBoundingBox(extent)
        return query.BBox(
            extent.xMinimum(), extent.yMinimum(), extent.xMaximum(), extent.yMaximum()
        )


def _resolve_table(url: str) -> tuple[metadata.TableMetadata, str]:
    """Fetch ``url`` and follow it to a table's metadata. Runs off the GUI thread."""
    document = network.fetch_json(url)
    classified = catalog.classify(document, url)
    if classified.kind == "table":
        table = metadata.parse(document, source_url=url)
        return table, classified.table.title if classified.table else url
    if classified.table is not None:
        ref = classified.table
        table_document = network.fetch_json(ref.metadata_url)
        return metadata.parse(table_document, source_url=ref.metadata_url), ref.title
    raise IcebergToolkitError(
        _("{url} is not an Iceberg table or a STAC collection that names one").format(url=url)
    )
