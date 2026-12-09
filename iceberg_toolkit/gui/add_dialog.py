"""The Add Iceberg Table dialog: paste a URL or pick a saved table.

Two tabs: Custom URL, and the saved tables (grouped, display-only).
Editing the saved tables happens on the plugin's options page
(gui/settings_page.py), reached through the gear button, so this
dialog stays uncluttered.
"""

from __future__ import annotations

from typing import Any

from ..core import catalog, metadata, presets, query, scope
from ..core.errors import IcebergToolkitError
from ..core.i18n import _
from ..qgis_io import duckdb_env, duckdb_install, iceberg_layer, network, tasks
from ..qgis_io import settings as settings_mod
from ..qgis_io.canvas import canvas_bbox
from ..qgis_io.runner import Runner


class AddTableDialog:
    """Collects a table choice and scope, then loads it in the background."""

    def __init__(self, iface: Any) -> None:
        from qgis.PyQt.QtWidgets import (
            QDialog,
            QLabel,
            QLineEdit,
            QTabWidget,
            QTreeWidget,
            QVBoxLayout,
            QWidget,
        )

        self.iface = iface
        # What is known about the current selection, all of it free of a
        # data scan except _view_rows, which the user asks for.
        self._table: metadata.TableMetadata | None = None
        self._total_rows: int | None = None
        self._stated_rows: int | None = None
        self._view_rows: int | None = None
        self._title = ""
        self._resolving = ""
        self._planned = scope.Plan()
        # Built by _build_scope; signals can fire before that runs.
        self.verdict: Any = None
        self.count_button: Any = None
        self.dialog = QDialog(iface.mainWindow())
        self.dialog.setWindowTitle(_("Add Iceberg Table"))
        self.dialog.setMinimumWidth(560)
        column = QVBoxLayout(self.dialog)

        self.tabs = QTabWidget()
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText(
            _("Iceberg metadata.json URL, or a STAC collection with iceberg assets")
        )
        self.url_edit.editingFinished.connect(self._resolve_selection)
        url_page = QWidget()
        url_layout = QVBoxLayout(url_page)
        url_layout.addWidget(self.url_edit)
        url_layout.addStretch()
        self.tabs.addTab(url_page, _("URL"))

        self.saved_tree = QTreeWidget()
        self.saved_tree.setHeaderHidden(True)
        self.saved_tree.itemDoubleClicked.connect(lambda _item, _column: self._add())
        self.saved_tree.currentItemChanged.connect(lambda _now, _before: self._resolve_selection())
        self.tabs.addTab(self.saved_tree, _("Saved tables"))
        self.tabs.currentChanged.connect(lambda _index: self._resolve_selection())

        column.addWidget(self.tabs)

        self.info = QLabel(_("Pick a table, or paste a URL, and choose Add."))
        self.info.setWordWrap(True)
        column.addWidget(self.info)

        column.addWidget(self._build_scope())

        column.addLayout(self._build_buttons())
        self._fill_saved()

    def _build_scope(self) -> Any:
        """The "what will load" box: extent, row limit, and the verdict."""
        from qgis.PyQt.QtWidgets import (
            QFormLayout,
            QGroupBox,
            QHBoxLayout,
            QLabel,
            QPushButton,
            QRadioButton,
            QSpinBox,
            QVBoxLayout,
        )

        box = QGroupBox(_("What to load"))
        layout = QVBoxLayout(box)

        extent_row = QHBoxLayout()
        self.whole_table = QRadioButton(_("Whole table"))
        self.whole_table.setChecked(True)
        self.map_view = QRadioButton(_("Current map view"))
        extent_row.addWidget(self.whole_table)
        extent_row.addWidget(self.map_view)
        extent_row.addStretch()
        self.count_button = QPushButton(_("Count rows in view"))
        self.count_button.setEnabled(False)
        self.count_button.clicked.connect(self._count_view)
        extent_row.addWidget(self.count_button)
        layout.addLayout(extent_row)

        form = QFormLayout()
        self.limit_box = QSpinBox()
        self.limit_box.setRange(0, 100_000_000)
        self.limit_box.setValue(scope.DEFAULT_LIMIT)
        self.limit_box.setSpecialValueText(_("no limit"))
        self.limit_box.setToolTip(
            _(
                "A safety net, not a selection: rows over the limit are dropped "
                "in whole blocks, wherever they fall."
            )
        )
        form.addRow(_("Row limit"), self.limit_box)
        layout.addLayout(form)

        self.verdict = QLabel()
        self.verdict.setWordWrap(True)
        layout.addWidget(self.verdict)

        self.whole_table.toggled.connect(lambda _on: self._refresh_plan())
        self.limit_box.valueChanged.connect(lambda _value: self._refresh_plan())
        self._refresh_plan()
        return box

    # -- resolving the selected table --------------------------------------

    def _resolve_selection(self) -> None:
        """Read the selected table's metadata so the plan can be honest.

        Cheap: one or two small JSON fetches, no data scan. Runs on every
        selection change, so a stale answer for a table the user has since
        moved off is dropped rather than shown.
        """
        url = self._selected_url()
        if url == self._resolving:
            return
        self._resolving = url
        self._forget_table()
        if not url:
            self._say(_("Pick a table, or paste a URL, and choose Add."))
            return
        self._say(_("Reading table metadata…"))

        def work() -> tuple[metadata.TableMetadata, str, int | None]:
            return _resolve_table(url)

        def done(task: Any) -> None:
            if self._resolving != url:
                return  # the user moved on; this answer is about the past
            if task.error is not None:
                self._say(_("Could not read the table: {error}").format(error=task.error))
                return
            table, title, stated = task.result
            self._stated_rows = stated
            self._describe_table(table, title)

        tasks.submit(tasks.make_task(_("Iceberg: read table metadata"), work), done)

    # -- the plan ----------------------------------------------------------

    def _plan(self) -> scope.Plan:
        """What the current choices would read from the selected table."""
        if self.verdict is None:
            return scope.Plan()
        return scope.Plan(
            total_rows=self._total_rows,
            view_rows=self._view_rows,
            use_view=self.map_view.isChecked(),
            limit=self.limit_box.value() or None,
        )

    def _refresh_plan(self) -> None:
        """Restate what will load, and enable counting only when it applies."""
        if self.verdict is None:
            return  # a signal fired while the dialog was still being built
        plan = self._plan()
        self.verdict.setText(scope.describe(plan))
        self.count_button.setEnabled(
            plan.use_view and self._table is not None and self._view_rows is None
        )
        self.dialog.adjustSize()

    def _forget_table(self) -> None:
        """Drop what was known about the last selection."""
        self._table = None
        self._title = ""
        self._stated_rows = None
        self._total_rows = None
        self._view_rows = None
        self._refresh_plan()

    def _describe_table(self, table: metadata.TableMetadata, title: str) -> None:
        """Remember a resolved table and say what it holds."""
        self._table = table
        self._title = title
        self._total_rows = self._stated_rows if self._stated_rows is not None else table.row_count
        self._view_rows = None
        geometry = table.geometry_columns
        where = (
            _("{crs} geometry").format(crs=geometry[0].crs)
            if geometry
            else _("no geometry: an attribute table")
        )
        self._say(
            _("{title} — {columns} columns, {where}.").format(
                title=title, columns=len(table.columns), where=where
            )
        )
        self._refresh_plan()

    def _count_view(self) -> None:
        """Count the rows inside the current map view, in the background."""
        table = self._table
        if table is None:
            return
        try:
            backend = duckdb_env.probe()
        except IcebergToolkitError as error:
            self._say(str(error))
            return
        bbox = self._canvas_bbox()
        if bbox is None:
            self._say(_("The map view is empty, so there is nothing to count."))
            return
        self.count_button.setEnabled(False)
        self._set_busy(True, _("Counting rows in the map view…"))
        runner = Runner(backend)

        def work() -> int:
            return iceberg_layer.count_in_bbox(runner, table, bbox)

        def done(task: Any) -> None:
            self._set_busy(False, "")
            if task.error is not None:
                self._say(_("Could not count: {error}").format(error=task.error))
                self._refresh_plan()
                return
            self._view_rows = int(task.result)
            self._refresh_plan()

        task = tasks.make_task(_("Iceberg: count rows in view"), work)
        task.on_cancel = runner.cancel
        tasks.submit(task, done)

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
        self._set_busy(True, _("Loading…"))
        plan = self._plan()
        self._planned = plan
        bbox = self._canvas_bbox() if plan.use_view else None
        limit = plan.effective_limit
        known, known_title = self._table, self._title
        runner = Runner(backend)

        def work() -> iceberg_layer.Materialized:
            table, title, _stated = (
                (known, known_title, None) if known is not None else _resolve_table(url)
            )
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
            _("{name}: {outcome}").format(
                name=layer.name(),
                outcome=scope.outcome(self._planned, layer.featureCount()),
            )
        )

    def _set_busy(self, busy: bool, message: str) -> None:  # noqa: FBT001
        self.add_button.setEnabled(not busy)
        if message:
            self._say(message)

    def _canvas_bbox(self) -> query.BBox | None:
        """The current map view as the rectangle a scan filters on."""
        return canvas_bbox(self.iface)


def _resolve_table(url: str) -> tuple[metadata.TableMetadata, str, int | None]:
    """Follow ``url`` to a table, its title, and any stated row count.

    The row count is the one a STAC collection states, None when it states
    none. Runs off the GUI thread; two small JSON fetches at most, and no
    data scan.
    """
    document = network.fetch_json(url)
    classified = catalog.classify(document, url)
    if classified.kind == "table":
        table = metadata.parse(document, source_url=url)
        return table, classified.table.title if classified.table else url, None
    if classified.table is not None:
        ref = classified.table
        table_document = network.fetch_json(ref.metadata_url)
        parsed = metadata.parse(table_document, source_url=ref.metadata_url)
        return parsed, ref.title, ref.row_count
    raise IcebergToolkitError(
        _("{url} is not an Iceberg table or a STAC collection with iceberg assets").format(url=url)
    )
