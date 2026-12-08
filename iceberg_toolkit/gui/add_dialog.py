"""The Add Iceberg Table dialog: pick a preset or paste a URL, get a layer.

Preset tables live in tabs the user fully owns: every tab can be
renamed, removed, or added to, and every entry edited. The edited state
persists in QgsSettings; a fresh install starts with the public
iceberg-testbed tables (core/presets.py). The last tab is always
Custom URL.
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
            QDialogButtonBox,
            QFormLayout,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QPushButton,
            QSpinBox,
            QTabWidget,
            QVBoxLayout,
        )

        self.iface = iface
        self.dialog = QDialog(iface.mainWindow())
        self.dialog.setWindowTitle(_("Add Iceberg Table"))
        self.dialog.setMinimumWidth(560)
        column = QVBoxLayout(self.dialog)

        self._tabs = list(
            presets.tabs_from_text(settings_mod.preset_tabs_text()) or presets.default_tabs()
        )
        self.tabs = QTabWidget()
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText(
            _("Iceberg metadata.json URL, or a STAC collection that names one")
        )
        self._build_tabs()
        self.tabs.currentChanged.connect(self._tab_changed)
        column.addWidget(self.tabs)

        edits = QHBoxLayout()
        self.entry_buttons = []
        for label, slot in (
            (_("Add entry"), self._entry_add),
            (_("Edit"), self._entry_edit),
            (_("Remove"), self._entry_remove),
        ):
            button = QPushButton(label)
            button.clicked.connect(slot)
            self.entry_buttons.append(button)
            edits.addWidget(button)
        edits.addStretch()
        self.tab_buttons = []
        for label, slot in (
            (_("New tab"), self._tab_add),
            (_("Rename tab"), self._tab_rename),
            (_("Delete tab"), self._tab_delete),
        ):
            button = QPushButton(label)
            button.clicked.connect(slot)
            self.tab_buttons.append(button)
            edits.addWidget(button)
        column.addLayout(edits)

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
        column.addWidget(buttons)
        self.buttons = buttons
        self._tab_changed()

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

    # -- the preset tabs -------------------------------------------------

    def _build_tabs(self) -> None:
        """(Re)build every tab page from self._tabs, keeping the position."""
        from qgis.PyQt.QtCore import Qt
        from qgis.PyQt.QtWidgets import QListWidget, QListWidgetItem, QVBoxLayout, QWidget

        current = self.tabs.currentIndex()
        self.tabs.blockSignals(True)
        while self.tabs.count():
            self.tabs.removeTab(0)
        self._lists = []
        for tab in self._tabs:
            rows = QListWidget()
            for preset in tab.presets:
                label = preset.title
                if preset.rows is not None:
                    label += _(" ({count} rows)").format(count=f"{preset.rows:,}")
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, preset.url)
                item.setToolTip(preset.url)
                rows.addItem(item)
            rows.itemDoubleClicked.connect(lambda _item: self._add())
            self._lists.append(rows)
            page = QWidget()
            layout = QVBoxLayout(page)
            layout.setContentsMargins(0, 4, 0, 0)
            layout.addWidget(rows)
            self.tabs.addTab(page, tab.name)
        url_page = QWidget()
        url_layout = QVBoxLayout(url_page)
        url_layout.setContentsMargins(0, 4, 0, 0)
        url_layout.addWidget(self.url_edit)
        url_layout.addStretch()
        self.tabs.addTab(url_page, _("Custom URL"))
        self.tabs.blockSignals(False)
        self.tabs.setCurrentIndex(min(max(current, 0), self.tabs.count() - 1))

    def _on_custom_tab(self) -> bool:
        return self.tabs.currentIndex() >= len(self._tabs)

    def _tab_changed(self, _index: int = 0) -> None:
        on_presets = not self._on_custom_tab()
        for button in self.entry_buttons:
            button.setEnabled(on_presets)
        self.tab_buttons[1].setEnabled(on_presets)
        self.tab_buttons[2].setEnabled(on_presets)

    def _save_tabs(self) -> None:
        settings_mod.set_preset_tabs_text(presets.tabs_to_text(tuple(self._tabs)))
        self._build_tabs()
        self._tab_changed()

    def _selected_url(self) -> str:
        from qgis.PyQt.QtCore import Qt

        if self._on_custom_tab():
            return self.url_edit.text().strip()
        rows = self._lists[self.tabs.currentIndex()]
        item = rows.currentItem()
        return str(item.data(Qt.ItemDataRole.UserRole)) if item else ""

    def _ask_entry(self, title: str = "", url: str = "") -> tuple[str, str] | None:
        from qgis.PyQt.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLineEdit

        box = QDialog(self.dialog)
        box.setWindowTitle(_("Preset table"))
        form = QFormLayout(box)
        title_edit = QLineEdit(title)
        url_edit = QLineEdit(url)
        url_edit.setMinimumWidth(420)
        form.addRow(_("Title"), title_edit)
        form.addRow(_("URL"), url_edit)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(box.accept)
        buttons.rejected.connect(box.reject)
        form.addRow(buttons)
        if box.exec() != QDialog.DialogCode.Accepted or not url_edit.text().strip():
            return None
        return title_edit.text().strip() or url_edit.text().strip(), url_edit.text().strip()

    def _entry_add(self) -> None:
        index = self.tabs.currentIndex()
        asked = self._ask_entry()
        if asked is None:
            return
        tab = self._tabs[index]
        self._tabs[index] = presets.PresetTab(
            tab.name, (*tab.presets, presets.Preset(asked[0], asked[1]))
        )
        self._save_tabs()

    def _entry_edit(self) -> None:
        index = self.tabs.currentIndex()
        row = self._lists[index].currentRow()
        if row < 0:
            return
        tab = self._tabs[index]
        old = tab.presets[row]
        asked = self._ask_entry(old.title, old.url)
        if asked is None:
            return
        rows = old.rows if asked[1] == old.url else None
        new = list(tab.presets)
        new[row] = presets.Preset(asked[0], asked[1], rows)
        self._tabs[index] = presets.PresetTab(tab.name, tuple(new))
        self._save_tabs()

    def _entry_remove(self) -> None:
        index = self.tabs.currentIndex()
        row = self._lists[index].currentRow()
        if row < 0:
            return
        tab = self._tabs[index]
        new = list(tab.presets)
        del new[row]
        self._tabs[index] = presets.PresetTab(tab.name, tuple(new))
        self._save_tabs()

    def _tab_add(self) -> None:
        from qgis.PyQt.QtWidgets import QInputDialog

        name, accepted = QInputDialog.getText(self.dialog, _("New tab"), _("Tab name"))
        if not accepted or not name.strip():
            return
        self._tabs.append(presets.PresetTab(name.strip()))
        self._save_tabs()
        self.tabs.setCurrentIndex(len(self._tabs) - 1)

    def _tab_rename(self) -> None:
        from qgis.PyQt.QtWidgets import QInputDialog

        index = self.tabs.currentIndex()
        if self._on_custom_tab():
            return
        name, accepted = QInputDialog.getText(
            self.dialog, _("Rename tab"), _("Tab name"), text=self._tabs[index].name
        )
        if not accepted or not name.strip():
            return
        self._tabs[index] = presets.PresetTab(name.strip(), self._tabs[index].presets)
        self._save_tabs()

    def _tab_delete(self) -> None:
        from qgis.PyQt.QtWidgets import QMessageBox

        index = self.tabs.currentIndex()
        if self._on_custom_tab():
            return
        tab = self._tabs[index]
        if tab.presets:
            answer = QMessageBox.question(
                self.dialog,
                _("Delete tab"),
                _("Delete the tab {name} and its {count} entries?").format(
                    name=tab.name, count=len(tab.presets)
                ),
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        del self._tabs[index]
        self._save_tabs()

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
