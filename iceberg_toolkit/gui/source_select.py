"""Add Iceberg Data: the panel, in both the places it appears.

One widget, two homes. It is a ``QgsAbstractDataSourceWidget``, so QGIS
shows it as a tab in the Data Source Manager beside PostgreSQL and
GeoPackage, and the toolbar button hosts the same widget in a window of
its own. There is no second implementation: the Browse tab walks
catalogs through the same :func:`~..qgis_io.catalog_source.source_for`
the Browser panel uses.

It shows one column no built-in provider does: the row count. For a real
database counting rows is expensive, which is why PostgreSQL's table
list has no such column. An Iceberg table's count is arithmetic over its
current snapshot's summary, so it is free, and it is the number that
decides whether adding the table is a good idea.
"""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

from qgis.core import QgsApplication, QgsProviderRegistry
from qgis.gui import QgsAbstractDataSourceWidget, QgsSourceSelectProvider
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core import catalog, localcat, metadata, restcat, scope
from ..core import connections as conn
from ..core.errors import IcebergToolkitError
from ..core.i18n import _
from ..qgis_io import (
    catalog_source,
    duckdb_env,
    iceberg_layer,
    localcat_store,
    network,
    registry,
    tasks,
)
from ..qgis_io.canvas import canvas_bbox
from ..qgis_io.runner import Runner

if TYPE_CHECKING:
    from ..core.query import BBox

_ICON = Path(__file__).resolve().parent.parent / "icon.svg"

# What the tree carries on each row, beyond what it displays.
_ROLE_KIND = Qt.ItemDataRole.UserRole
_ROLE_PAYLOAD = Qt.ItemDataRole.UserRole + 1

_KIND_CATALOG = "catalog"
_KIND_NAMESPACE = "namespace"
_KIND_TABLE = "table"
_KIND_PENDING = "pending"


def _count(rows: int | None) -> str:
    return f"{rows:,}" if rows is not None else ""


class IcebergSourceSelect(QgsAbstractDataSourceWidget):
    """Pick an Iceberg table and add it to the project as a working copy."""

    def __init__(
        self,
        parent: QWidget | None = None,
        fl: Any = None,
        widgetMode: Any = None,  # noqa: N803 - Qt/QGIS parameter name
    ) -> None:
        flags = fl if fl is not None else Qt.WindowType.Widget
        mode = widgetMode if widgetMode is not None else QgsProviderRegistry.WidgetMode.Standalone
        super().__init__(parent, flags, mode)
        self.setWindowTitle(_("Add Iceberg Data"))
        self.setObjectName("icebergSourceSelect")
        self._table: metadata.TableMetadata | None = None
        self._title = ""
        self._resolving = ""
        self._view_rows: int | None = None
        self._planned = scope.Plan()
        self.verdict: Any = None
        self.count_button: Any = None

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_browse(), _("Browse"))
        self.tabs.addTab(self._build_url(), _("URL"))
        self.tabs.currentChanged.connect(self._resolve_selection)
        layout.addWidget(self.tabs)
        self.info = QLabel(_("Choose a table, or paste a URL."))
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        layout.addWidget(self._build_scope())
        layout.addLayout(self._build_buttons())
        self.setMinimumWidth(640)
        self._fill_catalogs()

    # -- the Browse tab -------------------------------------------------

    def _build_browse(self) -> QWidget:
        page = QWidget()
        box = QVBoxLayout(page)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([_("Name"), _("Rows"), _("Geometry"), _("CRS")])
        self.tree.setColumnWidth(0, 280)
        self.tree.itemExpanded.connect(self._expand)
        self.tree.currentItemChanged.connect(self._resolve_selection)
        self.tree.itemDoubleClicked.connect(self._maybe_add)
        box.addWidget(self.tree)
        row = QHBoxLayout()
        add_table = QPushButton(_("Add Table…"))
        add_table.setToolTip(_("Record a table's URL in My Catalog"))
        add_table.clicked.connect(self._add_table_to_catalog)
        row.addWidget(add_table)
        add_catalog = QPushButton(_("Add Catalog…"))
        add_catalog.setToolTip(_("Connect to a catalog and browse all of it"))
        add_catalog.clicked.connect(self._add_catalog)
        row.addWidget(add_catalog)
        row.addStretch()
        refresh = QPushButton(_("Refresh"))
        refresh.clicked.connect(self._fill_catalogs)
        row.addWidget(refresh)
        box.addLayout(row)
        return page

    def _fill_catalogs(self) -> None:
        self.tree.clear()
        for connection in registry.all_connections():
            row = QTreeWidgetItem([connection.name, "", "", ""])
            row.setData(0, _ROLE_KIND, _KIND_CATALOG)
            row.setData(0, _ROLE_PAYLOAD, connection.name)
            if connection.writable:
                row.setIcon(0, QgsApplication.getThemeIcon("/mIconFolderParams.svg"))
            elif connection.is_static:
                row.setIcon(0, QIcon(str(_ICON)))
            else:
                row.setIcon(0, QgsApplication.getThemeIcon("/mIconConnect.svg"))
            self._mark_unread(row)
            self.tree.addTopLevelItem(row)

    def _mark_unread(self, row: QTreeWidgetItem) -> None:
        """Give a row a placeholder child, so it shows an expand arrow."""
        pending = QTreeWidgetItem([_("Reading…"), "", "", ""])
        pending.setData(0, _ROLE_KIND, _KIND_PENDING)
        row.addChild(pending)

    def _is_unread(self, row: QTreeWidgetItem) -> bool:
        return row.childCount() == 1 and row.child(0).data(0, _ROLE_KIND) == _KIND_PENDING

    def _connection_of(self, row: QTreeWidgetItem) -> conn.Connection | None:
        """The catalog a row belongs to, walking up to the top level."""
        found = row
        while found.parent() is not None:
            found = found.parent()
        name = found.data(0, _ROLE_PAYLOAD)
        for connection in registry.all_connections():
            if connection.name == name:
                return connection
        return None

    def _namespace_of(self, row: QTreeWidgetItem) -> tuple[str, ...]:
        """The namespace path a row sits at, from its ancestry."""
        levels: list[str] = []
        found: QTreeWidgetItem | None = row
        while found is not None and found.parent() is not None:
            if found.data(0, _ROLE_KIND) == _KIND_NAMESPACE:
                levels.insert(0, str(found.data(0, _ROLE_PAYLOAD)))
            found = found.parent()
        return tuple(levels)

    def _expand(self, row: QTreeWidgetItem) -> None:
        """Read one level of a catalog, in the background."""
        if not self._is_unread(row):
            return
        connection = self._connection_of(row)
        if connection is None:
            return
        kind = row.data(0, _ROLE_KIND)
        namespace = self._namespace_of(row) if kind == _KIND_NAMESPACE else ()
        if kind == _KIND_CATALOG and connection.writable:
            with suppress(IcebergToolkitError):
                registry.ensure_local_catalog()
        source = catalog_source.source_for(connection)

        def done(task: Any) -> None:
            row.takeChildren()
            if task.error is not None:
                row.addChild(QTreeWidgetItem([str(task.error), "", "", ""]))
                return
            self._fill_level(row, connection, task.result)

        task = tasks.make_task(
            _("Iceberg: read catalog"), lambda: catalog_source.read_level(source, namespace)
        )
        tasks.submit(task, done)

    def _fill_level(
        self, row: QTreeWidgetItem, connection: conn.Connection, level: catalog_source.Level
    ) -> None:
        """Put one read level into the tree."""
        for found in level.namespaces:
            child = QTreeWidgetItem([found[-1], "", "", ""])
            child.setData(0, _ROLE_KIND, _KIND_NAMESPACE)
            child.setData(0, _ROLE_PAYLOAD, found[-1])
            child.setIcon(0, QgsApplication.getThemeIcon("/mIconDbSchema.svg"))
            self._mark_unread(child)
            row.addChild(child)
        for table in level.tables:
            if connection.hides(conn.identifier(table.namespace, table.name)):
                continue
            detail = level.details.get(table.name)
            child = QTreeWidgetItem(
                [
                    table.name,
                    _count(detail.rows if detail else None),
                    detail.geometry if detail else "",
                    detail.crs if detail else "",
                ]
            )
            child.setData(0, _ROLE_KIND, _KIND_TABLE)
            child.setData(0, _ROLE_PAYLOAD, table)
            spatial = detail is None or detail.geometry != ""
            child.setIcon(
                0,
                QIcon(str(_ICON))
                if spatial
                else QgsApplication.getThemeIcon("/mIconTableLayer.svg"),
            )
            row.addChild(child)

    # -- the URL tab ----------------------------------------------------

    def _build_url(self) -> QWidget:
        page = QWidget()
        box = QVBoxLayout(page)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText(
            _("A table's metadata.json, a STAC collection, or a catalog URL")
        )
        self.url_edit.editingFinished.connect(self._resolve_selection)
        box.addWidget(self.url_edit)
        self.remember = QCheckBox(_("Also record this table in My Catalog"))
        self.remember.setToolTip(_("Keep it in your own catalog, so it is here next time"))
        self.remember.setChecked(True)
        box.addWidget(self.remember)
        box.addStretch()
        return page

    # -- what gets copied -----------------------------------------------

    def _build_scope(self) -> QGroupBox:
        group = QGroupBox(_("Working copy"))
        box = QVBoxLayout(group)
        box.addWidget(
            _dim(
                _(
                    "Adding a table downloads a working copy: an ordinary "
                    "GeoPackage on your disk, not the table itself. You edit the "
                    "copy, and later commit it back."
                )
            )
        )
        row = QHBoxLayout()
        self.whole_table = QRadioButton(_("Whole table"))
        self.whole_table.setChecked(True)
        self.whole_table.toggled.connect(self._refresh_plan)
        row.addWidget(self.whole_table)
        self.map_view = QRadioButton(_("Current map view"))
        row.addWidget(self.map_view)
        row.addStretch()
        self.count_button = QPushButton(_("Count rows in view"))
        self.count_button.setEnabled(False)
        self.count_button.clicked.connect(self._count_view)
        row.addWidget(self.count_button)
        box.addLayout(row)
        limit_row = QHBoxLayout()
        self.limit_on = QCheckBox(_("Stop after"))
        self.limit_on.setToolTip(
            _(
                "A safety net, not a selection: rows over the limit are dropped "
                "in whole blocks, wherever they fall."
            )
        )
        self.limit_on.toggled.connect(self._limit_toggled)
        limit_row.addWidget(self.limit_on)
        self.limit_box = QSpinBox()
        self.limit_box.setRange(1, 100_000_000)
        self.limit_box.setValue(scope.DEFAULT_LIMIT)
        self.limit_box.setEnabled(False)
        self.limit_box.valueChanged.connect(self._refresh_plan)
        limit_row.addWidget(self.limit_box)
        limit_row.addWidget(QLabel(_("rows")))
        limit_row.addStretch()
        box.addLayout(limit_row)
        self.verdict = QLabel()
        self.verdict.setWordWrap(True)
        box.addWidget(self.verdict)
        return group

    def _build_buttons(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addStretch()
        self.install_button = QPushButton(_("Install DuckDB"))
        self.install_button.hide()
        self.install_button.clicked.connect(self._install)
        row.addWidget(self.install_button)
        self.add_button = QPushButton(_("Add to Project"))
        self.add_button.setDefault(True)
        self.add_button.clicked.connect(self.addButtonClicked)
        row.addWidget(self.add_button)
        return row

    def _limit_toggled(self, on: bool) -> None:  # noqa: FBT001 - a Qt slot
        self.limit_box.setEnabled(on)
        self._refresh_plan()

    def _plan(self) -> scope.Plan:
        if self.verdict is None:
            return scope.Plan()
        return scope.Plan(
            total_rows=self._table.row_count if self._table else None,
            view_rows=self._view_rows,
            use_view=self.map_view.isChecked(),
            limit=self.limit_box.value() if self.limit_on.isChecked() else None,
        )

    def _refresh_plan(self) -> None:
        if self.verdict is None or self.count_button is None:
            return
        plan = self._plan()
        self._planned = plan
        said = scope.describe(plan)
        if scope.should_warn(plan.total_rows, use_view=plan.use_view):
            said = scope.warning(plan.total_rows or 0) + " " + said
        self.verdict.setText(said)
        self.count_button.setEnabled(plan.use_view and self._table is not None)

    # -- resolving what is selected --------------------------------------

    def _selected_url(self) -> str:
        if self.tabs.currentIndex() == 1:
            return self.url_edit.text().strip()
        return ""

    def _selected_table(self) -> tuple[conn.Connection, restcat.TableName] | None:
        row = self.tree.currentItem()
        if row is None or row.data(0, _ROLE_KIND) != _KIND_TABLE:
            return None
        connection = self._connection_of(row)
        if connection is None:
            return None
        return connection, row.data(0, _ROLE_PAYLOAD)

    def _forget_table(self) -> None:
        self._table = None
        self._title = ""
        self._view_rows = None
        self._refresh_plan()

    def _resolve_selection(self) -> None:
        """Read the chosen table's metadata, so the panel can state its size."""
        self._view_rows = None
        picked = self._selected_table()
        url = self._selected_url()
        if picked is None and not url:
            self._forget_table()
            self.info.setText(_("Choose a table, or paste a URL."))
            return
        key = url or f"{picked[0].name}:{picked[1]}"  # type: ignore[index]
        if self._resolving == key:
            return
        self._resolving = key
        self.info.setText(_("Reading table metadata…"))

        def work() -> tuple[metadata.TableMetadata, str]:
            if picked is not None:
                connection, table = picked
                source = catalog_source.source_for(connection)
                return source.load(table), table.name
            return _resolve_url(url)

        def done(task: Any) -> None:
            if self._resolving != key:
                return
            self._resolving = ""
            if task.error is not None:
                self._forget_table()
                self.info.setText(_("Could not read the table: {error}").format(error=task.error))
                return
            self._table, self._title = task.result
            self.info.setText(self._describe_table())
            self._refresh_plan()

        tasks.submit(tasks.make_task(_("Iceberg: read table metadata"), work), done)

    def _describe_table(self) -> str:
        table = self._table
        if table is None:
            return ""
        geometry = table.geometry_columns
        where = (
            _("{crs} geometry").format(crs=geometry[0].crs)
            if geometry
            else _("no geometry: an attribute table")
        )
        return _("{title} — {columns} columns, {where}.").format(
            title=self._title, columns=len(table.columns), where=where
        )

    def _canvas_bbox(self) -> BBox | None:
        from qgis.utils import iface

        return canvas_bbox(iface) if iface is not None else None

    def _count_view(self) -> None:
        """Count the rows inside the map view: the one number that costs a read."""
        table = self._table
        bbox = self._canvas_bbox()
        if table is None or bbox is None:
            self.info.setText(_("The map view is empty, so there is nothing to count."))
            return
        try:
            runner = Runner(duckdb_env.probe())
        except IcebergToolkitError as error:
            self.info.setText(str(error))
            return
        self.info.setText(_("Counting rows in the map view…"))
        self.count_button.setEnabled(False)

        def work() -> int:
            return iceberg_layer.count_in_bbox(runner, table, bbox)

        def done(task: Any) -> None:
            self.count_button.setEnabled(True)
            if task.error is not None:
                self.info.setText(_("Could not count: {error}").format(error=task.error))
                return
            self._view_rows = int(task.result)
            self.info.setText(self._describe_table())
            self._refresh_plan()

        tasks.submit(tasks.make_task(_("Iceberg: count rows in view"), work), done)

    # -- catalog management from here -------------------------------------

    def _add_catalog(self) -> None:
        from .browser import ask_connection

        connection = ask_connection(self)
        if connection is None:
            return
        registry.save(connection)
        self._fill_catalogs()

    def _add_table_to_catalog(self) -> None:
        """Record a table's URL in the user's own catalog."""
        from qgis.PyQt.QtWidgets import QInputDialog

        url, chose = QInputDialog.getText(
            self, _("Add Table"), _("Table metadata.json or STAC collection URL")
        )
        if not chose or not url.strip():
            return
        group, chose = QInputDialog.getText(self, _("Add Table"), _("Group"), text="standalone")
        if not chose:
            return
        name = Path(url.strip().split("?", 1)[0]).parent.name or url.strip()
        try:
            localcat_store.register(
                registry.ensure_local_catalog(),
                (localcat.safe_segment(group or "standalone"),),
                name,
                url.strip(),
            )
        except IcebergToolkitError as error:
            self.info.setText(str(error))
            return
        self._fill_catalogs()

    # -- adding --------------------------------------------------------

    def _maybe_add(self, row: QTreeWidgetItem) -> None:
        if row.data(0, _ROLE_KIND) == _KIND_TABLE:
            self.addButtonClicked()

    def addButtonClicked(self) -> None:
        """Copy the chosen table into the project. QGIS calls this too."""
        from qgis.utils import iface

        if iface is None:
            return
        picked = self._selected_table()
        url = self._selected_url()
        if picked is None and not url:
            self.info.setText(_("Choose a table, or paste a URL, first."))
            return
        try:
            backend = duckdb_env.probe()
        except IcebergToolkitError as error:
            self.info.setText(str(error))
            self.install_button.show()
            return
        runner = Runner(backend)
        plan = self._plan()
        self._planned = plan
        bbox = self._canvas_bbox() if plan.use_view else None
        known, title = self._table, self._title
        remember = url and self.remember.isChecked()

        def work() -> iceberg_layer.Materialized:
            table, name = (known, title) if known is not None else _resolve_url(url)
            spec = iceberg_layer.build_spec(
                table, snapshot_id=None, bbox=bbox, limit=plan.effective_limit
            )
            made = iceberg_layer.materialize(runner, spec, name, iceberg_layer.srs_of(table))
            if remember and table.source_url:
                _remember(name, table.source_url)
            return made

        self.info.setText(_("Copying…"))
        self.add_button.setEnabled(False)

        def done(task: Any) -> None:
            self.add_button.setEnabled(True)
            if task.error is not None:
                self.info.setText(_("Could not add the table: {error}").format(error=task.error))
                return
            layer = iceberg_layer.load(iface, task.result)
            self.info.setText(
                _("{name}: {outcome}").format(
                    name=layer.name(),
                    outcome=scope.outcome(self._planned, layer.featureCount()),
                )
            )
            if remember:
                self._fill_catalogs()

        task = tasks.make_task(_("Iceberg: copy table"), work)
        task.on_cancel = runner.cancel
        tasks.submit(task, done)

    def _install(self) -> None:
        from ..qgis_io import duckdb_install

        self.info.setText(_("Installing DuckDB… this can take a minute."))
        self.install_button.setEnabled(False)

        def done(task: Any) -> None:
            self.install_button.setEnabled(True)
            if task.error is not None:
                self.info.setText(_("Install failed: {error}").format(error=task.error))
                return
            self.install_button.hide()
            self.info.setText(_("DuckDB is ready."))

        tasks.submit(
            tasks.make_task(
                _("Iceberg: install DuckDB"),
                lambda: duckdb_install.install(duckdb_install.managed_dir()),
            ),
            done,
        )

    # -- QGIS's own hooks ------------------------------------------------

    def reset(self) -> None:
        """Clear the panel. QGIS calls this when its tab is reopened."""
        self.url_edit.clear()
        self._forget_table()
        self._fill_catalogs()

    def refresh(self) -> None:
        """Re-read the catalogs. QGIS calls this on its refresh action."""
        self._fill_catalogs()

    def configureFromUri(self, uri: str | None) -> bool:
        """Open with a URL already filled in, as a drop or a link does."""
        self.show_with_url(str(uri or ""))
        return True

    def show_with_url(self, url: str) -> None:
        """Put ``url`` in the URL tab and select it."""
        self.url_edit.setText(url)
        self.tabs.setCurrentIndex(1)
        self._resolve_selection()


def _dim(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setEnabled(False)
    return label


def _remember(name: str, metadata_url: str) -> None:
    """Record a table added by URL in the user's own catalog."""
    # Already there, or the folder will not take it: either way, not
    # worth failing an add the user asked for.
    with suppress(IcebergToolkitError):
        localcat_store.register(
            registry.ensure_local_catalog(), ("standalone",), name, metadata_url
        )


def _resolve_url(url: str) -> tuple[metadata.TableMetadata, str]:
    """A pasted URL's table, whether it is metadata or a STAC collection."""
    document = network.fetch_json(url)
    classified = catalog.classify(document, url)
    if classified.kind == "table":
        return metadata.parse(document, source_url=url), classified.table.title  # type: ignore[union-attr]
    if classified.table is not None:
        pointed = classified.table.metadata_url
        return (
            metadata.parse(network.fetch_json(pointed), source_url=pointed),
            classified.table.title,
        )
    raise IcebergToolkitError(
        _(
            "{url} is not an Iceberg table or a STAC collection with iceberg "
            "assets. If it is a catalog, use Add Catalog instead."
        ).format(url=url)
    )


class IcebergSourceSelectProvider(QgsSourceSelectProvider):
    """Puts Iceberg in the Data Source Manager, beside the databases."""

    def providerKey(self) -> str:
        """The provider this tab adds data for."""
        return "iceberg_toolkit"  # i18n: skip - a key, not a label

    def name(self) -> str:
        """The registry's name for this tab, used to open it by page."""
        return "iceberg_toolkit"  # i18n: skip - a key, not a label

    def text(self) -> str:
        """The tab's label."""
        return _("Iceberg")

    def toolTip(self) -> str:
        """The tab's tooltip."""
        return _("Add a working copy of an Iceberg table")

    def icon(self) -> QIcon:
        """The tab's icon."""
        return QIcon(str(_ICON))

    def ordering(self) -> int:
        """Sit with the databases, which is what a catalog is closest to."""
        return int(QgsSourceSelectProvider.Ordering.OrderDatabaseProvider)

    def capabilities(self) -> Any:
        """Say that a URI can configure this tab, for drops and links."""
        return QgsSourceSelectProvider.Capability.ConfigureFromUri

    def createDataSourceWidget(
        self,
        parent: QWidget | None = None,
        fl: Any = None,
        widgetMode: Any = None,  # noqa: N803 - Qt/QGIS parameter name
    ) -> QgsAbstractDataSourceWidget:
        """Build the panel QGIS will host in its tab."""
        mode = widgetMode if widgetMode is not None else QgsProviderRegistry.WidgetMode.Embedded
        return IcebergSourceSelect(parent, fl, mode)
