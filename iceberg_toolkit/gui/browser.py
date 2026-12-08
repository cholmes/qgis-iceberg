"""The "Iceberg Catalogs" entry in the Browser panel.

First-class Iceberg REST catalogs (Polaris, Lakekeeper, R2 Data
Catalog, S3 Tables, ...): save a connection, expand its namespaces,
and load any table with a double click. QGIS builds Browser children
in a worker thread, so the REST calls in createChildren never block
the GUI.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from qgis.core import (
    Qgis,
    QgsDataCollectionItem,
    QgsDataItem,
    QgsDataItemProvider,
    QgsDataProvider,
    QgsErrorItem,
)
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction

from ..core import restcat
from ..core.errors import IcebergToolkitError
from ..core.i18n import _
from ..qgis_io import duckdb_env, iceberg_layer, rest_client, tasks
from ..qgis_io import settings as settings_mod
from ..qgis_io.runner import Runner

if TYPE_CHECKING:
    from qgis.PyQt.QtWidgets import QWidget

PROVIDER_KEY = "iceberg_toolkit"
_ICON = Path(__file__).resolve().parent.parent / "icon.svg"
_ROOT_PATH = "iceberg:/"
# Browser loads skip the scope dialog, so they get a safety net.
_DEFAULT_LIMIT = 500_000


def _saved() -> tuple[restcat.CatalogEntry, ...]:
    return restcat.entries_from_text(settings_mod.catalogs_text())


def _save(entries: tuple[restcat.CatalogEntry, ...]) -> None:
    settings_mod.set_catalogs_text(restcat.entries_to_text(entries))


def ask_catalog(
    parent: QWidget | None, entry: restcat.CatalogEntry | None = None
) -> restcat.CatalogEntry | None:
    """A small dialog collecting one catalog connection, or None."""
    from qgis.PyQt.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLineEdit

    box = QDialog(parent)
    box.setWindowTitle(_("Iceberg Catalog Connection"))
    form = QFormLayout(box)
    name_edit = QLineEdit(entry.name if entry else "")
    uri_edit = QLineEdit(entry.uri if entry else "")
    uri_edit.setMinimumWidth(420)
    uri_edit.setPlaceholderText(_("https://catalog.example.com/iceberg"))
    warehouse_edit = QLineEdit(entry.warehouse if entry else "")
    token_edit = QLineEdit(entry.token if entry else "")
    token_edit.setEchoMode(QLineEdit.EchoMode.Password)
    form.addRow(_("Name"), name_edit)
    form.addRow(_("Catalog URI"), uri_edit)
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
    return restcat.CatalogEntry(
        name=name_edit.text().strip() or uri,
        uri=uri,
        warehouse=warehouse_edit.text().strip(),
        token=token_edit.text().strip(),
    )


class TableItem(QgsDataItem):
    """One table: double click or "Add Layer to Project" loads it."""

    def __init__(
        self,
        parent: QgsDataItem | None,
        client: rest_client.RestCatalog,
        table: restcat.TableName,
        path: str,
    ) -> None:
        super().__init__(Qgis.BrowserItemType.Custom, parent, table.name, path, PROVIDER_KEY)
        self._client = client
        self._table = table
        self.setIcon(QIcon(str(_ICON)))
        self.setState(Qgis.BrowserItemState.Populated)

    def handleDoubleClick(self) -> bool:
        """Load this table as a layer, in the background."""
        self._load()
        return True

    def actions(self, parent: QWidget | None) -> list[QAction]:
        """Return "Add Layer to Project"."""
        add = QAction(_("Add Layer to Project"), parent)
        add.triggered.connect(self._load)
        return [add]

    def _load(self) -> None:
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
        client, table = self._client, self._table
        title = table.name

        def work() -> iceberg_layer.Materialized:
            parsed = client.load(table)
            spec = iceberg_layer.build_spec(
                parsed, snapshot_id=None, bbox=None, limit=_DEFAULT_LIMIT
            )
            return iceberg_layer.materialize(runner, spec, title, iceberg_layer.srs_of(parsed))

        def done(task: Any) -> None:
            if task.error is not None:
                iface.messageBar().pushMessage(
                    _("Iceberg Toolkit"),
                    _("Could not load {name}: {error}").format(name=title, error=task.error),
                    level=Qgis.MessageLevel.Warning,
                )
                return
            layer = iceberg_layer.load(iface, task.result)
            iface.messageBar().pushMessage(
                _("Iceberg Toolkit"),
                _("Added {name} with {count} features.").format(
                    name=layer.name(), count=layer.featureCount()
                ),
                level=Qgis.MessageLevel.Success,
            )

        task = tasks.make_task(_("Iceberg: load table"), work)
        task.on_cancel = runner.cancel
        tasks.submit(task, done)


class NamespaceItem(QgsDataCollectionItem):
    """One namespace: child namespaces first, then its tables."""

    def __init__(
        self,
        parent: QgsDataItem | None,
        client: rest_client.RestCatalog,
        namespace: tuple[str, ...],
        path: str,
    ) -> None:
        super().__init__(parent, namespace[-1], path, PROVIDER_KEY)
        self._client = client
        self._namespace = namespace

    def createChildren(self) -> list[QgsDataItem]:
        """Return child namespaces, then this namespace's tables."""
        children: list[QgsDataItem] = []
        try:
            nested = self._client.namespaces(self._namespace)
        except IcebergToolkitError:
            # Some catalogs reject nested listing outright; their tables
            # still matter.
            nested = ()
        children.extend(
            NamespaceItem(None, self._client, child, f"{self.path()}/{child[-1]}")
            for child in nested
        )
        try:
            found = self._client.tables(self._namespace)
        except IcebergToolkitError as error:
            children.append(QgsErrorItem(None, str(error), f"{self.path()}/error"))
            return children
        children.extend(
            TableItem(None, self._client, table, f"{self.path()}/{table.name}") for table in found
        )
        return children


class CatalogItem(QgsDataCollectionItem):
    """One saved catalog connection."""

    def __init__(self, parent: QgsDataItem | None, entry: restcat.CatalogEntry) -> None:
        super().__init__(parent, entry.name, f"{_ROOT_PATH}{entry.name}", PROVIDER_KEY)
        self._entry = entry
        self.setIcon(QIcon(str(_ICON)))

    def createChildren(self) -> list[QgsDataItem]:
        """Return the catalog's top-level namespaces."""
        client = rest_client.RestCatalog(self._entry)
        try:
            found = client.namespaces()
        except IcebergToolkitError as error:
            return [QgsErrorItem(None, str(error), f"{self.path()}/error")]
        return [
            NamespaceItem(None, client, namespace, f"{self.path()}/{namespace[-1]}")
            for namespace in found
        ]

    def actions(self, parent: QWidget | None) -> list[QAction]:
        """Return "Edit Connection…", "Remove Connection", and "Refresh"."""
        edit = QAction(_("Edit Connection…"), parent)
        edit.triggered.connect(self._edit)
        remove = QAction(_("Remove Connection"), parent)
        remove.triggered.connect(self._remove)
        refresh = QAction(_("Refresh"), parent)
        refresh.triggered.connect(self.refresh)
        return [edit, remove, refresh]

    def _edit(self) -> None:
        changed = ask_catalog(None, self._entry)
        if changed is None:
            return
        _save(tuple(changed if saved.name == self._entry.name else saved for saved in _saved()))
        self._entry = changed
        root = self.parent()
        if root is not None:
            root.refresh()

    def _remove(self) -> None:
        _save(tuple(saved for saved in _saved() if saved.name != self._entry.name))
        root = self.parent()
        if root is not None:
            root.refresh()


class IcebergRootItem(QgsDataCollectionItem):
    """The "Iceberg Catalogs" root: one child per saved connection."""

    def __init__(self, parent: QgsDataItem | None = None) -> None:
        super().__init__(parent, _("Iceberg Catalogs"), _ROOT_PATH, PROVIDER_KEY)
        self.setIcon(QIcon(str(_ICON)))

    def createChildren(self) -> list[QgsDataItem]:
        """Return one item per saved connection, read from settings each time."""
        return [CatalogItem(None, entry) for entry in _saved()]

    def actions(self, parent: QWidget | None) -> list[QAction]:
        """Return "New Catalog Connection…" and "Refresh"."""
        new = QAction(_("New Catalog Connection…"), parent)
        new.triggered.connect(self._new)
        refresh = QAction(_("Refresh"), parent)
        refresh.triggered.connect(self.refresh)
        return [new, refresh]

    def _new(self) -> None:
        entry = ask_catalog(None)
        if entry is None:
            return
        _save((*_saved(), entry))
        self.refresh()


class IcebergDataItemProvider(QgsDataItemProvider):
    """Adds the "Iceberg Catalogs" entry to the Browser panel."""

    def name(self) -> str:
        """Return the provider's name, shown nowhere but QGIS's own logs."""
        return "Iceberg Toolkit"  # i18n: skip - shown only in QGIS logs

    def capabilities(self) -> QgsDataProvider.DataCapability:
        """Return that this provider offers a network root item."""
        return QgsDataProvider.DataCapability.Net

    def createDataItem(
        self, path: str | None, parent_item: QgsDataItem | None
    ) -> QgsDataItem | None:
        """Return the root item for an empty path."""
        if not path:
            return IcebergRootItem(parent_item)
        return None
