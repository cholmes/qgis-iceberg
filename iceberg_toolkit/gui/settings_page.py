"""The Iceberg Toolkit options page: QGIS's Settings > Options tab.

Where the saved tables are managed (groups and entries, stored as JSON
through core/presets.py) and where the DuckDB CLI path lives. The add
dialog only displays the saved tables; every edit happens here, the
pattern gpq_downloader's settings page set.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from qgis.gui import QgsFileWidget, QgsOptionsPageWidget, QgsOptionsWidgetFactory
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import (
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from ..core import presets
from ..core.i18n import _
from ..qgis_io import settings as settings_mod

PAGE_OBJECT_NAME = "icebergToolkitOptions"
_ICON = Path(__file__).resolve().parent.parent / "icon.svg"


def ask_preset(parent: Any, title: str = "", url: str = "") -> tuple[str, str] | None:
    """A small dialog collecting one saved table, or None."""
    from qgis.PyQt.QtWidgets import QDialog, QDialogButtonBox, QLineEdit

    box = QDialog(parent)
    box.setWindowTitle(_("Saved table"))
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


class SettingsPage(QgsOptionsPageWidget):
    """The options page: saved tables and the DuckDB CLI path."""

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.setObjectName(PAGE_OBJECT_NAME)
        column = QVBoxLayout(self)

        column.addWidget(QLabel(_("Saved tables, as the Add Iceberg Table dialog shows them:")))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([_("Title"), _("URL")])
        self.tree.setColumnWidth(0, 260)
        column.addWidget(self.tree)
        buttons = QHBoxLayout()
        for label, slot in (
            (_("New group"), self._group_add),
            (_("Add table"), self._table_add),
            (_("Edit…"), self._edit),
            (_("Remove"), self._remove),
            (_("Restore defaults"), self._restore),
        ):
            button = QPushButton(label)
            button.clicked.connect(slot)
            buttons.addWidget(button)
        buttons.addStretch()
        column.addLayout(buttons)

        form = QFormLayout()
        self.cli_widget = QgsFileWidget(self)
        self.cli_widget.setStorageMode(QgsFileWidget.StorageMode.GetFile)
        self.cli_widget.setFilePath(settings_mod.duckdb_cli_path())
        form.addRow(_("DuckDB CLI path (optional)"), self.cli_widget)
        column.addLayout(form)

        self._fill(
            presets.tabs_from_text(settings_mod.preset_tabs_text()) or presets.default_tabs()
        )

    # -- the tree ----------------------------------------------------------

    def _fill(self, tabs: tuple[presets.PresetTab, ...]) -> None:
        self.tree.clear()
        for tab in tabs:
            group = QTreeWidgetItem([tab.name, ""])
            group.setFlags(group.flags() | Qt.ItemFlag.ItemIsEditable)
            for preset in tab.presets:
                child = QTreeWidgetItem([preset.title, preset.url])
                if preset.rows is not None:
                    child.setData(0, Qt.ItemDataRole.UserRole, preset.rows)
                group.addChild(child)
            self.tree.addTopLevelItem(group)
        self.tree.expandAll()

    def _gathered(self) -> tuple[presets.PresetTab, ...]:
        tabs = []
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            found = []
            for j in range(group.childCount()):
                child = group.child(j)
                rows = child.data(0, Qt.ItemDataRole.UserRole)
                found.append(
                    presets.Preset(
                        child.text(0), child.text(1), rows if isinstance(rows, int) else None
                    )
                )
            tabs.append(presets.PresetTab(group.text(0), tuple(found)))
        return tuple(tabs)

    def _group_add(self) -> None:
        from qgis.PyQt.QtWidgets import QInputDialog

        name, accepted = QInputDialog.getText(self, _("New group"), _("Group name"))
        if accepted and name.strip():
            group = QTreeWidgetItem([name.strip(), ""])
            self.tree.addTopLevelItem(group)

    def _table_add(self) -> None:
        current = self.tree.currentItem()
        if current is None:
            return
        group = current if current.parent() is None else current.parent()
        asked = ask_preset(self)
        if asked is None:
            return
        group.addChild(QTreeWidgetItem([asked[0], asked[1]]))
        group.setExpanded(True)

    def _edit(self) -> None:
        current = self.tree.currentItem()
        if current is None:
            return
        if current.parent() is None:
            self.tree.editItem(current, 0)
            return
        asked = ask_preset(self, current.text(0), current.text(1))
        if asked is None:
            return
        if asked[1] != current.text(1):
            current.setData(0, Qt.ItemDataRole.UserRole, None)
        current.setText(0, asked[0])
        current.setText(1, asked[1])

    def _remove(self) -> None:
        current = self.tree.currentItem()
        if current is None:
            return
        parent = current.parent()
        if parent is None:
            self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(current))
        else:
            parent.removeChild(current)

    def _restore(self) -> None:
        self._fill(presets.default_tabs())

    def apply(self) -> None:
        """Write the page back to settings. QGIS calls this on OK/Apply."""
        settings_mod.set_preset_tabs_text(presets.tabs_to_text(self._gathered()))
        settings_mod.set_duckdb_cli_path(self.cli_widget.filePath().strip())


class SettingsPageFactory(QgsOptionsWidgetFactory):
    """Registered with iface.registerOptionsWidgetFactory() in plugin.py."""

    def __init__(self) -> None:
        super().__init__()
        self.setTitle(_("Iceberg Toolkit"))
        self.setKey(PAGE_OBJECT_NAME)
        self.setIcon(QIcon(str(_ICON)))

    def createWidget(self, parent: Any = None) -> SettingsPage:
        """Return a fresh page. QGIS calls this each time Options opens."""
        return SettingsPage(parent)
