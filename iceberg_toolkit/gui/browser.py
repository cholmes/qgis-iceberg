"""The "Iceberg" entry in the Browser panel.

One tree over every catalog the user has: their own, on disk, and
whichever remote ones they have connected to - an Iceberg REST service
(Polaris, Lakekeeper, R2 Data Catalog, S3 Tables, ...) or a published
tree of files. The actions follow QGIS's database providers, because a
catalog is the same kind of thing as a database connection: new, edit,
duplicate, remove, refresh.

What a table does when you add it is the one place this differs from
PostGIS. There is no live view: adding copies rows into a GeoPackage on
disk - the working copy - which is what you then see and edit. The
wording here says so, and :mod:`..core.scope` says how much was copied.

QGIS builds Browser children in a worker thread, so the reads in
createChildren never block the GUI.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsDataCollectionItem,
    QgsDataItem,
    QgsDataItemProvider,
    QgsDataProvider,
    QgsErrorItem,
)
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction

from ..core import connections as conn
from ..core import localcat, restcat, scope
from ..core.errors import IcebergToolkitError
from ..core.i18n import _
from ..qgis_io import catalog_source, duckdb_env, iceberg_layer, localcat_store, registry, tasks
from ..qgis_io.canvas import canvas_bbox
from ..qgis_io.runner import Runner

if TYPE_CHECKING:
    from qgis.PyQt.QtWidgets import QWidget

PROVIDER_KEY = "iceberg_toolkit"
_ICON = Path(__file__).resolve().parent.parent / "icon.svg"
_ROOT_PATH = "iceberg:/"
# Telling a geometry table from an attribute table costs one load-table
# call each, so a wide namespace stops probing and shows plain icons.
_PROBE_LIMIT = 100


@dataclass(frozen=True)
class Opened:
    """A catalog being browsed: its record, its walker, and the view.

    These three always travel together - every item needs the walker to
    read, the record to know what may be done, and the flag to decide
    what to list - so they move as one.
    """

    connection: conn.Connection
    source: catalog_source.CatalogSource
    show_hidden: bool = False

    @property
    def root(self) -> Path:
        """The folder of a catalog we own, for the writer."""
        return Path(self.connection.uri)


@dataclass(frozen=True)
class Hint:
    """What a table's schema says about it, for its icon and tooltip.

    ``spatial`` is None when the schema could not be read, which leaves
    the icon neutral rather than claiming the table has no geometry.
    """

    spatial: bool | None = None
    tooltip: str = ""
    rows: int | None = None


def probe(source: catalog_source.CatalogSource, table: restcat.TableName) -> Hint:
    """Read ``table``'s schema far enough to say whether it is geospatial.

    An unreadable table is still worth listing, just without the hint.
    """
    try:
        parsed = source.load(table)
    except IcebergToolkitError:
        return Hint()
    rows = parsed.row_count
    geometry = parsed.geometry_columns
    if not geometry:
        return Hint(
            spatial=False,
            rows=rows,
            tooltip=_("Attribute table: no geometry column ({count} columns)").format(
                count=len(parsed.columns)
            ),
        )
    names = ", ".join(f"{column.name} ({column.crs})" for column in geometry)
    detail = _("Geometry: {columns}").format(columns=names)
    if rows is not None:
        detail += "\n" + _("{rows} rows").format(rows=f"{rows:,}")
    return Hint(spatial=True, rows=rows, tooltip=detail)


def ask_connection(
    parent: QWidget | None, connection: conn.Connection | None = None
) -> conn.Connection | None:
    """A dialog collecting one catalog connection, or None if cancelled."""
    from qgis.PyQt.QtWidgets import (
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QFormLayout,
        QLineEdit,
    )

    box = QDialog(parent)
    box.setWindowTitle(_("Iceberg Catalog Connection"))
    form = QFormLayout(box)
    kind_box = QComboBox()
    # A service to ask, or a published tree of files. Both are catalogs;
    # only the way in differs.
    kind_box.addItem(_("Iceberg REST service"), conn.KIND_REST)
    kind_box.addItem(_("Published files (static or STAC)"), conn.KIND_STATIC)
    if connection is not None and connection.is_static:
        kind_box.setCurrentIndex(1)
    name_edit = QLineEdit(connection.name if connection else "")
    uri_edit = QLineEdit(connection.uri if connection else "")
    uri_edit.setMinimumWidth(420)
    uri_edit.setPlaceholderText(_("https://catalog.example.com/iceberg"))
    warehouse_edit = QLineEdit(connection.warehouse if connection else "")
    token_edit = QLineEdit(connection.token if connection else "")
    token_edit.setEchoMode(QLineEdit.EchoMode.Password)
    form.addRow(_("Catalog type"), kind_box)
    form.addRow(_("Name"), name_edit)
    form.addRow(_("Catalog URI or folder"), uri_edit)
    form.addRow(_("Warehouse (optional)"), warehouse_edit)
    form.addRow(_("Bearer token (optional)"), token_edit)
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    buttons.accepted.connect(box.accept)
    buttons.rejected.connect(box.reject)
    form.addRow(buttons)
    if box.exec() != QDialog.DialogCode.Accepted or not uri_edit.text().strip():
        return None
    uri = uri_edit.text().strip()
    wanted = name_edit.text().strip() or uri
    # A name is an identity here, as it is for every QGIS provider, so a
    # new connection may not take one that is already in use.
    name = wanted if connection and wanted == connection.name else registry.unique_name(wanted)
    return conn.Connection(
        name=name,
        kind=str(kind_box.currentData()),
        uri=uri,
        warehouse=warehouse_edit.text().strip(),
        token=token_edit.text().strip(),
        hidden=connection.hidden if connection else (),
    )


class TableItem(QgsDataItem):
    """One table. Adding it copies rows into a working copy on disk."""

    def __init__(
        self,
        parent: QgsDataItem | None,
        opened: Opened,
        table: restcat.TableName,
        path: str,
        hint: Hint = Hint(),
    ) -> None:
        super().__init__(Qgis.BrowserItemType.Custom, parent, table.name, path, PROVIDER_KEY)
        self._opened = opened
        self._table = table
        # A table with no geometry becomes an attribute table, so it wears
        # QGIS's own attribute-table icon instead of the Iceberg one.
        if hint.spatial is False:
            self.setIcon(QgsApplication.getThemeIcon("/mIconTableLayer.svg"))
        else:
            self.setIcon(QIcon(str(_ICON)))
        if hint.tooltip:
            self.setToolTip(hint.tooltip)
        self.setState(Qgis.BrowserItemState.Populated)

    def handleDoubleClick(self) -> bool:
        """Copy this table into the project, in the background."""
        self._add(at_view=False)
        return True

    def actions(self, parent: QWidget | None) -> list[QAction]:
        """What can be done with one table."""
        found: list[QAction] = []
        add = QAction(_("Add to QGIS Project"), parent)
        add.setToolTip(_("Copy this table into a GeoPackage you can edit"))
        add.triggered.connect(lambda: self._add(at_view=False))
        found.append(add)
        at_view = QAction(_("Add to Project at Current Map View"), parent)
        at_view.setToolTip(_("Copy only what the map view holds"))
        at_view.triggered.connect(lambda: self._add(at_view=True))
        found.append(at_view)
        hide = QAction(_("Hide Table"), parent)
        hide.triggered.connect(self._hide)
        found.append(hide)
        if self._opened.connection.writable:
            drop = QAction(_("Remove Table from Catalog"), parent)
            drop.setToolTip(_("Forget where this table is. Its data is left alone."))
            drop.triggered.connect(self._unregister)
            found.append(drop)
        return found

    def _refresh_connection(self) -> None:
        parent = self.parent()
        while parent is not None and not isinstance(parent, CatalogItem):
            parent = parent.parent()
        (parent or self).refresh()

    def _hide(self) -> None:
        table_id = conn.identifier(self._table.namespace, self._table.name)
        registry.save(conn.hide(self._opened.connection, table_id))
        self._refresh_connection()

    def _unregister(self) -> None:
        from qgis.PyQt.QtWidgets import QMessageBox

        answer = QMessageBox.question(
            None,
            _("Remove Table from Catalog"),
            _(
                "Remove <b>{name}</b> from {catalog}?<br><br>This forgets where "
                "the table is. The table itself is not touched."
            ).format(name=self._table.name, catalog=self._opened.connection.name),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        localcat_store.unregister(self._opened.root, self._table)
        self._refresh_connection()

    def _add(self, *, at_view: bool) -> None:
        """Copy the table into the project as a working copy.

        The whole-table row count is arithmetic over the snapshot
        summary, so deciding costs nothing; only the copying reads data.
        """
        from qgis.utils import iface

        if iface is None:
            return
        try:
            backend = duckdb_env.probe()
        except IcebergToolkitError as error:
            iface.messageBar().pushMessage(
                _("Iceberg Toolkit"), str(error), level=Qgis.MessageLevel.Warning
            )
            return
        runner = Runner(backend)
        source, table = self._opened.source, self._table
        title = table.name
        view = canvas_bbox(iface) if at_view else None
        chosen: dict[str, scope.Plan] = {}

        def work() -> iceberg_layer.Materialized:
            parsed = source.load(table)
            # No limit unless the user asked for one: the whole table is
            # the honest default, and its size was stated before this ran.
            plan = scope.Plan(total_rows=parsed.row_count, use_view=view is not None)
            chosen["plan"] = plan
            spec = iceberg_layer.build_spec(parsed, snapshot_id=None, bbox=view, limit=None)
            return iceberg_layer.materialize(runner, spec, title, iceberg_layer.srs_of(parsed))

        def done(task: Any) -> None:
            if task.error is not None:
                iface.messageBar().pushMessage(
                    _("Iceberg Toolkit"),
                    _("Could not add {name}: {error}").format(name=title, error=task.error),
                    level=Qgis.MessageLevel.Warning,
                )
                return
            layer = iceberg_layer.load(iface, task.result)
            plan = chosen.get("plan", scope.Plan())
            iface.messageBar().pushMessage(
                _("Iceberg Toolkit"),
                _("{name}: {outcome}").format(
                    name=layer.name(), outcome=scope.outcome(plan, layer.featureCount())
                ),
                level=Qgis.MessageLevel.Success,
            )

        task = tasks.make_task(_("Iceberg: copy table"), work)
        task.on_cancel = runner.cancel
        tasks.submit(task, done)


class NamespaceItem(QgsDataCollectionItem):
    """One namespace: child namespaces first, then its tables."""

    def __init__(
        self,
        parent: QgsDataItem | None,
        opened: Opened,
        namespace: tuple[str, ...],
        path: str,
    ) -> None:
        super().__init__(parent, namespace[-1], path, PROVIDER_KEY)
        self._opened = opened
        self._namespace = namespace
        self.setIcon(QgsApplication.getThemeIcon("/mIconDbSchema.svg"))

    def createChildren(self) -> list[QgsDataItem]:
        """Return child namespaces, then this namespace's tables."""
        children: list[QgsDataItem] = []
        try:
            nested = self._opened.source.namespaces(self._namespace)
        except IcebergToolkitError:
            # Some catalogs reject nested listing outright; their tables
            # still matter.
            nested = ()
        children.extend(
            NamespaceItem(None, self._opened, child, f"{self.path()}/{child[-1]}")
            for child in nested
        )
        try:
            found = self._opened.source.tables(self._namespace)
        except IcebergToolkitError as error:
            children.append(QgsErrorItem(None, str(error), f"{self.path()}/error"))
            return children
        shown = [table for table in found if self._shows(table)]
        probing = len(shown) <= _PROBE_LIMIT
        for table in shown:
            hint = probe(self._opened.source, table) if probing else Hint()
            children.append(
                TableItem(None, self._opened, table, f"{self.path()}/{table.name}", hint)
            )
        return children

    def _shows(self, table: restcat.TableName) -> bool:
        if self._opened.show_hidden:
            return True
        return not self._opened.connection.hides(conn.identifier(table.namespace, table.name))

    def actions(self, parent: QWidget | None) -> list[QAction]:
        """What can be done with one namespace of a catalog we own."""
        found: list[QAction] = []
        if self._opened.connection.writable:
            drop = QAction(_("Remove Group"), parent)
            drop.setToolTip(_("Forget this group and the tables listed in it"))
            drop.triggered.connect(self._remove)
            found.append(drop)
        refresh = QAction(_("Refresh"), parent)
        refresh.triggered.connect(self.refresh)
        found.append(refresh)
        return found

    def _remove(self) -> None:
        from qgis.PyQt.QtWidgets import QMessageBox

        answer = QMessageBox.question(
            None,
            _("Remove Group"),
            _(
                "Remove the group <b>{name}</b> and the {count} table(s) listed "
                "in it?<br><br>The tables themselves are not touched."
            ).format(
                name=self._namespace[-1],
                count=len(localcat_store.table_names(self._opened.root, self._namespace)),
            ),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        localcat_store.remove_namespace(self._opened.root, self._namespace)
        parent = self.parent()
        (parent or self).refresh()


class CatalogItem(QgsDataCollectionItem):
    """One catalog: the user's own, or one they have connected to."""

    def __init__(self, parent: QgsDataItem | None, connection: conn.Connection) -> None:
        super().__init__(parent, connection.name, f"{_ROOT_PATH}{connection.name}", PROVIDER_KEY)
        self._connection = connection
        self._show_hidden = False
        # A catalog the user owns is a different thing from one they are
        # visiting, and the icon says which before any menu is opened.
        if connection.writable:
            self.setIcon(QgsApplication.getThemeIcon("/mIconFolderParams.svg"))
        elif connection.is_static:
            self.setIcon(QIcon(str(_ICON)))
        else:
            self.setIcon(QgsApplication.getThemeIcon("/mIconConnect.svg"))
        if connection.hidden:
            self.setToolTip(_("{count} table(s) hidden").format(count=len(connection.hidden)))

    def createChildren(self) -> list[QgsDataItem]:
        """Return the catalog's top-level namespaces."""
        if self._connection.writable:
            # A folder the user has never put anything in is an empty
            # catalog, not a broken one.
            try:
                registry.ensure_local_catalog()
            except IcebergToolkitError as error:
                return [QgsErrorItem(None, str(error), f"{self.path()}/error")]
        opened = Opened(
            self._connection, catalog_source.source_for(self._connection), self._show_hidden
        )
        try:
            found = opened.source.namespaces()
        except IcebergToolkitError as error:
            return [QgsErrorItem(None, str(error), f"{self.path()}/error")]
        return [
            NamespaceItem(None, opened, namespace, f"{self.path()}/{namespace[-1]}")
            for namespace in found
        ]

    def actions(self, parent: QWidget | None) -> list[QAction]:
        """What can be done with one catalog."""
        found: list[QAction] = []
        refresh = QAction(_("Refresh"), parent)
        refresh.triggered.connect(self.refresh)
        found.append(refresh)
        if self._connection.writable:
            group = QAction(_("New Group…"), parent)
            group.triggered.connect(self._new_group)
            found.append(group)
        else:
            edit = QAction(_("Edit Connection…"), parent)
            edit.triggered.connect(self._edit)
            found.append(edit)
            duplicate = QAction(_("Duplicate Connection"), parent)
            duplicate.triggered.connect(self._duplicate)
            found.append(duplicate)
            remove = QAction(_("Remove Connection…"), parent)
            remove.triggered.connect(self._remove)
            found.append(remove)
        if self._connection.hidden:
            show = QAction(_("Show Hidden Tables"), parent)
            show.setCheckable(True)
            show.setChecked(self._show_hidden)
            show.toggled.connect(self._set_show_hidden)
            found.append(show)
            forget = QAction(_("Unhide All Tables"), parent)
            forget.triggered.connect(self._unhide_all)
            found.append(forget)
        return found

    def _set_show_hidden(self, shown: bool) -> None:  # noqa: FBT001 - a Qt slot
        self._show_hidden = shown
        self.refresh()

    def _unhide_all(self) -> None:
        registry.save(replace(self._connection, hidden=()))
        parent = self.parent()
        (parent or self).refresh()

    def _new_group(self) -> None:
        from qgis.PyQt.QtWidgets import QInputDialog

        name, chose = QInputDialog.getText(None, _("New Group"), _("Group name"))
        if not chose or not name.strip():
            return
        localcat_store.add_namespace(Path(self._connection.uri), (localcat.safe_segment(name),))
        self.refresh()

    def _edit(self) -> None:
        changed = ask_connection(None, self._connection)
        if changed is None:
            return
        if changed.name != self._connection.name:
            registry.remove(self._connection.name)
        registry.save(changed)
        self._connection = changed
        parent = self.parent()
        (parent or self).refresh()

    def _duplicate(self) -> None:
        copy = replace(
            self._connection,
            name=registry.unique_name(self._connection.name),
            owned=False,
            hidden=(),
        )
        registry.save(copy)
        parent = self.parent()
        (parent or self).refresh()

    def _remove(self) -> None:
        from qgis.PyQt.QtWidgets import QMessageBox

        answer = QMessageBox.question(
            None,
            _("Remove Connection"),
            _("Remove the connection <b>{name}</b>?").format(name=self._connection.name),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        registry.remove(self._connection.name)
        parent = self.parent()
        (parent or self).refresh()


class IcebergRootItem(QgsDataCollectionItem):
    """The "Iceberg" root: one child per catalog."""

    def __init__(self, parent: QgsDataItem | None = None) -> None:
        super().__init__(parent, _("Iceberg"), _ROOT_PATH, PROVIDER_KEY)
        self.setIcon(QIcon(str(_ICON)))

    def createChildren(self) -> list[QgsDataItem]:
        """Return one item per catalog, read from settings each time."""
        return [CatalogItem(None, connection) for connection in registry.all_connections()]

    def actions(self, parent: QWidget | None) -> list[QAction]:
        """The connection management QGIS users expect at a provider root."""
        new = QAction(_("New Catalog Connection…"), parent)
        new.triggered.connect(self._new)
        refresh = QAction(_("Refresh"), parent)
        refresh.triggered.connect(self.refresh)
        save = QAction(_("Save Connections…"), parent)
        save.triggered.connect(self._save_connections)
        load = QAction(_("Load Connections…"), parent)
        load.triggered.connect(self._load_connections)
        return [new, refresh, save, load]

    def _new(self) -> None:
        connection = ask_connection(None)
        if connection is None:
            return
        registry.save(connection)
        self.refresh()

    def _save_connections(self) -> None:
        from .manage_connections import save_connections

        save_connections(None)

    def _load_connections(self) -> None:
        from .manage_connections import load_connections

        if load_connections(None):
            self.refresh()


class IcebergDataItemProvider(QgsDataItemProvider):
    """Adds the "Iceberg" entry to the Browser panel."""

    def name(self) -> str:
        """Return the provider's name, shown nowhere but QGIS's own logs."""
        return "Iceberg Toolkit"  # i18n: skip - shown only in QGIS logs

    def capabilities(self) -> QgsDataProvider.DataCapability:
        """Return that this provider offers network and database roots."""
        return QgsDataProvider.DataCapability.Net | QgsDataProvider.DataCapability.Database

    def createDataItem(
        self, path: str | None, parent_item: QgsDataItem | None
    ) -> QgsDataItem | None:
        """Return the root item for an empty path."""
        if not path:
            return IcebergRootItem(parent_item)
        return None
