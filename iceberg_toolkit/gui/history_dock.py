"""The snapshot history dock: time travel and two-snapshot diffs.

Shows the snapshot list of the active Iceberg layer (newest first).
Selecting one snapshot opens it as a read-only time-travel layer with the
active layer's scope; selecting two diffs them into green/red/yellow
layers.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..core import diff, metadata
from ..core.errors import IcebergToolkitError
from ..core.i18n import _
from ..qgis_io import diff_layers, duckdb_env, iceberg_layer, network, tasks
from ..qgis_io import settings as settings_mod
from ..qgis_io.runner import Runner

if TYPE_CHECKING:
    from ..core.metadata import TableMetadata

SHORT_ID = 8


def short_id(snapshot_id: int) -> str:
    """A snapshot id cut down for layer names and labels."""
    return str(snapshot_id)[:SHORT_ID]


class HistoryDock:
    """A dock widget listing the active Iceberg layer's snapshots."""

    def __init__(self, iface: Any) -> None:
        from qgis.PyQt.QtCore import Qt
        from qgis.PyQt.QtWidgets import (
            QAbstractItemView,
            QDockWidget,
            QHBoxLayout,
            QLabel,
            QPushButton,
            QTableWidget,
            QVBoxLayout,
            QWidget,
        )

        self.iface = iface
        self._layer: Any = None
        self._table: TableMetadata | None = None
        self._saved: iceberg_layer.SavedLayer | None = None
        self.dock = QDockWidget(_("Iceberg History"), iface.mainWindow())
        self.dock.setObjectName("IcebergToolkitHistory")
        body = QWidget()
        column = QVBoxLayout(body)
        self.info = QLabel(_("Select an Iceberg layer."))
        self.info.setWordWrap(True)
        column.addWidget(self.info)
        self.rows = QTableWidget(0, 4)
        self.rows.setHorizontalHeaderLabels([_("When"), _("Operation"), _("Rows"), _("Tags")])
        self.rows.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.rows.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.rows.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.rows.verticalHeader().hide()
        self.rows.itemSelectionChanged.connect(self._selection_changed)
        column.addWidget(self.rows)
        buttons = QHBoxLayout()
        self.open_button = QPushButton(_("Open snapshot"))
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(self._open_snapshot)
        buttons.addWidget(self.open_button)
        self.diff_button = QPushButton(_("Diff snapshots"))
        self.diff_button.setEnabled(False)
        self.diff_button.clicked.connect(self._diff_snapshots)
        buttons.addWidget(self.diff_button)
        column.addLayout(buttons)
        self.dock.setWidget(body)
        iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self.dock.hide()
        iface.currentLayerChanged.connect(self._layer_changed)

    def unload(self) -> None:
        """Disconnect and remove the dock. Call on plugin unload."""
        from contextlib import suppress

        with suppress(TypeError, RuntimeError):
            self.iface.currentLayerChanged.disconnect(self._layer_changed)
        self.iface.removeDockWidget(self.dock)
        self.dock.deleteLater()

    def show(self) -> None:
        """Open the dock and read the active layer."""
        self.dock.show()
        self.dock.raise_()
        self._layer_changed(self.iface.activeLayer())

    # -- filling the table -------------------------------------------------

    def _layer_changed(self, layer: Any) -> None:
        if not self.dock.isVisible():
            return
        self._layer = None
        self._table = None
        self._saved = None
        self.rows.setRowCount(0)
        self._selection_changed()
        url = (
            settings_mod.layer_property(layer, settings_mod.METADATA_URL)
            if layer is not None
            else ""
        )
        if not url:
            self.info.setText(_("Select an Iceberg layer."))
            return
        self._layer = layer
        self._saved = iceberg_layer.saved_layer(layer)
        self.info.setText(_("Reading history of {name}…").format(name=layer.name()))

        def work() -> metadata.TableMetadata:
            return metadata.parse(network.fetch_json(url), source_url=url)

        task = tasks.make_task(_("Iceberg: read history"), work)
        tasks.submit(task, self._history_read)

    def _history_read(self, task: Any) -> None:
        if task.error is not None:
            self.info.setText(_("Could not read history: {error}").format(error=task.error))
            return
        self._table = task.result
        self._fill()

    def _fill(self) -> None:
        from qgis.PyQt.QtCore import Qt
        from qgis.PyQt.QtWidgets import QTableWidgetItem

        table = self._table
        if table is None:
            return
        snapshots = sorted(table.snapshots, key=lambda s: s.timestamp_ms, reverse=True)
        self.rows.setRowCount(len(snapshots))
        pinned = self._saved.snapshot_id if self._saved else None
        for row, snapshot in enumerate(snapshots):
            when = snapshot.when.strftime("%Y-%m-%d %H:%M")
            records = snapshot.total_records
            cells = (
                when,
                snapshot.operation,
                "" if records is None else f"{records:,}",
                ", ".join(table.tags_of(snapshot.snapshot_id)),
            )
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, snapshot.snapshot_id)
                if snapshot.snapshot_id in (pinned, table.current_snapshot_id):
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                self.rows.setItem(row, column, item)
        self.rows.resizeColumnsToContents()
        head = _("head") if pinned is None else _("snapshot {id}").format(id=short_id(pinned))
        self.info.setText(
            _("{count} snapshots. This layer shows the {head}.").format(
                count=len(snapshots), head=head
            )
        )

    def _selected_ids(self) -> list[int]:
        ids: list[int] = []
        from qgis.PyQt.QtCore import Qt

        for index in self.rows.selectionModel().selectedRows() if self.rows.model() else []:
            item = self.rows.item(index.row(), 0)
            if item is not None:
                ids.append(int(item.data(Qt.ItemDataRole.UserRole)))
        return ids

    def _selection_changed(self) -> None:
        count = len(self._selected_ids())
        self.open_button.setEnabled(count == 1)
        self.diff_button.setEnabled(count == 2)

    # -- time travel ---------------------------------------------------------

    def _backend(self) -> Any:
        try:
            return duckdb_env.probe()
        except IcebergToolkitError as error:
            self.info.setText(str(error))
            return None

    def _open_snapshot(self) -> None:
        table, saved = self._table, self._saved
        ids = self._selected_ids()
        if table is None or saved is None or len(ids) != 1:
            return
        backend = self._backend()
        if backend is None:
            return
        snapshot_id = ids[0]
        runner = Runner(backend)
        title = f"{saved.title or 'iceberg_table'}@{short_id(snapshot_id)}"
        spec = iceberg_layer.build_spec(
            table, snapshot_id=snapshot_id, bbox=saved.bbox, limit=saved.limit
        )
        srs = saved.srs or iceberg_layer.srs_of(table)
        self.info.setText(_("Opening snapshot {id}…").format(id=short_id(snapshot_id)))

        def work() -> iceberg_layer.Materialized:
            return iceberg_layer.materialize(runner, spec, title, srs)

        task = tasks.make_task(_("Iceberg: open snapshot"), work)
        task.on_cancel = runner.cancel
        tasks.submit(task, self._snapshot_opened)

    def _snapshot_opened(self, task: Any) -> None:
        if task.error is not None:
            self.info.setText(_("Could not open snapshot: {error}").format(error=task.error))
            return
        layer = iceberg_layer.load(self.iface, task.result, read_only=True)
        self.info.setText(_("Added {name}.").format(name=layer.name()))

    # -- diffing -------------------------------------------------------------

    def _diff_spec(self, old_id: int, new_id: int) -> diff.DiffSpec | None:
        table = self._table
        if table is None:
            return None
        identifier_names = tuple(
            column.name for column in table.columns if column.field_id in table.identifier_field_ids
        )
        old_names = tuple(column.name for column in table.columns_at(old_id))
        new_columns = table.columns_at(new_id)
        new_names = tuple(column.name for column in new_columns)
        common = tuple(name for name in new_names if name in set(old_names))
        keys = diff.guess_key_columns(identifier_names, common)
        if not keys:
            keys = self._ask_key(common)
        if not keys:
            return None
        # Compare the plain and geometry columns both sides hold; structs
        # and lists cannot land in a GeoPackage anyway.
        plain = tuple(column.name for column in new_columns if isinstance(column.type, str))
        compare = diff.comparable_columns(old_names, plain, keys)
        return diff.DiffSpec(
            metadata_url=table.source_url or "",
            old_snapshot_id=old_id,
            new_snapshot_id=new_id,
            key_columns=keys,
            compare_columns=compare,
        )

    def _ask_key(self, names: tuple[str, ...]) -> tuple[str, ...]:
        from qgis.PyQt.QtWidgets import QInputDialog

        if not names:
            return ()
        choice, accepted = QInputDialog.getItem(
            self.dock,
            _("Pick a key column"),
            _("The table names no row identifier. Which column identifies a row?"),
            list(names),
            0,
            editable=False,
        )
        return (choice,) if accepted and choice else ()

    def _diff_snapshots(self) -> None:
        table, saved = self._table, self._saved
        ids = self._selected_ids()
        if table is None or len(ids) != 2:
            return
        older, newer = sorted(ids, key=lambda i: table.snapshot(i).timestamp_ms)
        spec = self._diff_spec(older, newer)
        if spec is None:
            return
        backend = self._backend()
        if backend is None:
            return
        runner = Runner(backend)
        srs = (saved.srs if saved else None) or iceberg_layer.srs_of(table)
        base = (saved.title if saved else "") or "iceberg_table"
        title = f"{base} {short_id(older)}→{short_id(newer)}"
        self.info.setText(_("Diffing {title}…").format(title=title))

        def work() -> diff_layers.DiffResult:
            return diff_layers.run(runner, spec, srs, title)

        task = tasks.make_task(_("Iceberg: diff snapshots"), work)
        task.on_cancel = runner.cancel
        tasks.submit(task, self._diff_done)

    def _diff_done(self, task: Any) -> None:
        if task.error is not None:
            self.info.setText(_("Could not diff: {error}").format(error=task.error))
            return
        result = task.result
        if not result.total:
            self.info.setText(_("The two snapshots hold the same rows."))
            return
        diff_layers.load(result)
        self.info.setText(
            _("{added} added, {removed} removed, {changed} changed.").format(
                added=result.added, removed=result.removed, changed=result.changed
            )
        )
