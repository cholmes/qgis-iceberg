"""The Add Iceberg Table dialog: paste a URL or pick a saved table.

Two tabs: Custom URL, and the saved tables (grouped, display-only).
Editing the saved tables happens on the plugin's options page
(gui/settings_page.py), reached through the gear button, so this
dialog stays uncluttered.
"""

from __future__ import annotations

from typing import Any

from ..core import catalog, metadata, presets, query
from ..core.errors import IcebergToolkitError
from ..core.i18n import _
from ..qgis_io import duckdb_env, duckdb_install, iceberg_layer, network, tasks
from ..qgis_io import settings as settings_mod
from ..qgis_io.runner import Runner


class AddTableDialog:
    """Collects a table choice and scope, then loads it in the background."""

    def __init__(self, iface: Any) -> None:
        from qgis.PyQt.QtWidgets import (
            QCheckBox,
            QDialog,
            QFormLayout,
            QLabel,
            QLineEdit,
            QSpinBox,
            QTabWidget,
            QTreeWidget,
            QVBoxLayout,
            QWidget,
        )

        self.iface = iface
        self.dialog = QDialog(iface.mainWindow())
        self.dialog.setWindowTitle(_("Add Iceberg Table"))
        self.dialog.setMinimumWidth(560)
        column = QVBoxLayout(self.dialog)

        self.tabs = QTabWidget()
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText(
            _("Iceberg metadata.json URL, or a STAC collection with iceberg assets")
        )
        url_page = QWidget()
        url_layout = QVBoxLayout(url_page)
        url_layout.addWidget(self.url_edit)
        url_layout.addStretch()
        self.tabs.addTab(url_page, _("URL"))

        self.saved_tree = QTreeWidget()
        self.saved_tree.setHeaderHidden(True)
        self.saved_tree.itemDoubleClicked.connect(lambda _item, _column: self._add())
        self.tabs.addTab(self.saved_tree, _("Saved tables"))

        column.addWidget(self.tabs)

        self.info = QLabel(_("Pick a table, or paste a URL, and choose Add."))
        self.info.setWordWrap(True)
        column.addWidget(self.info)

        form = QFormLayout()
        self.canvas_only = QCheckBox(_("Only the current map view"))
        form.addRow(self.canvas_only)
        self.limit_box = QSpinBox()
        self.limit_box.setRange(0, 100_000_000)
        self.limit_box.setValue(500_000)
        self.limit_box.setSpecialValueText(_("no limit"))
        form.addRow(_("Row limit"), self.limit_box)
        column.addLayout(form)

        column.addLayout(self._build_buttons())
        self._fill_saved()

    def _build_buttons(self) -> Any:
        """The bottom row: settings at the left, Add and Cancel at the right."""
        from qgis.core import QgsApplication
        from qgis.PyQt.QtWidgets import QHBoxLayout, QPushButton, QToolButton

        button_row = QHBoxLayout()
        self.settings_button = QToolButton()
        self.settings_button.setToolTip(_("Edit the saved tables and other settings"))
        # QGIS's own options icon, the way gpq_downloader does it; the gear
        # glyph is the fallback for a font set without it.
        settings_icon = QgsApplication.getThemeIcon("/mActionOptions.svg")
        if settings_icon.isNull():
            self.settings_button.setText("⚙")  # i18n: skip - a gear glyph
        else:
            self.settings_button.setIcon(settings_icon)
        self.settings_button.clicked.connect(self._open_settings)
        button_row.addWidget(self.settings_button)
        button_row.addStretch()
        self.install_button = QPushButton(_("Install DuckDB"))
        self.install_button.clicked.connect(self._install)
        self.install_button.hide()
        button_row.addWidget(self.install_button)
        self.add_button = QPushButton(_("Add"))
        self.add_button.setDefault(True)
        self.add_button.clicked.connect(self._add)
        button_row.addWidget(self.add_button)
        cancel_button = QPushButton(_("Cancel"))
        cancel_button.clicked.connect(self.dialog.reject)
        button_row.addWidget(cancel_button)
        return button_row

    def show(self) -> None:
        """Open the dialog, rereading the saved tables."""
        self._fill_saved()
        self.dialog.show()
        self.dialog.raise_()

    def show_with_url(self, url: str) -> None:
        """Open the dialog prefilled with ``url``, on the URL tab."""
        self.url_edit.setText(url)
        self.tabs.setCurrentIndex(0)
        self.show()

    def _say(self, message: str) -> None:
        """Show ``message`` and grow the dialog to fit it.

        A word-wrapped label set after the dialog has sized itself does
        not make the dialog taller on its own; long error messages were
        clipped without the adjustSize.
        """
        self.info.setText(message)
        self.dialog.adjustSize()

    # -- the saved tables --------------------------------------------------

    def _fill_saved(self) -> None:
        from qgis.PyQt.QtCore import Qt
        from qgis.PyQt.QtWidgets import QTreeWidgetItem

        self.saved_tree.clear()
        tabs = presets.tabs_from_text(settings_mod.preset_tabs_text()) or presets.default_tabs()
        for tab in tabs:
            group = QTreeWidgetItem([tab.name])
            for preset in tab.presets:
                label = preset.title
                if preset.rows is not None:
                    label += _(" ({count} rows)").format(count=f"{preset.rows:,}")
                child = QTreeWidgetItem([label])
                child.setData(0, Qt.ItemDataRole.UserRole, preset.url)
                child.setToolTip(0, preset.url)
                group.addChild(child)
            self.saved_tree.addTopLevelItem(group)
        self.saved_tree.expandAll()

    def _open_settings(self) -> None:
        from .settings_page import PAGE_OBJECT_NAME

        self.iface.showOptionsDialog(self.dialog, PAGE_OBJECT_NAME)
        self._fill_saved()

    def _selected_url(self) -> str:
        from qgis.PyQt.QtCore import Qt

        if self.tabs.currentIndex() == 0:
            return self.url_edit.text().strip()
        item = self.saved_tree.currentItem()
        if item is None:
            return ""
        return str(item.data(0, Qt.ItemDataRole.UserRole) or "")

    # -- the add flow ----------------------------------------------------

    def _add(self) -> None:
        url = self._selected_url()
        if not url:
            self._say(_("Pick a table, or paste a URL, first."))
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
        if self._selected_url():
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
        self.add_button.setEnabled(not busy)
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
        _("{url} is not an Iceberg table or a STAC collection with iceberg assets").format(url=url)
    )
