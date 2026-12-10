"""The Iceberg Toolkit options page: QGIS's Settings > Options tab.

Three locations and nothing else. Catalogs and the tables in them are
managed where they are shown - the Browser panel and the Add Iceberg
Data window - because a list of data you use belongs beside the data,
not in a settings dialog. What is left here is genuinely settings: where
the user's own catalog lives, where working copies are written, and
which duckdb to run.

Both folders are shown with their defaults filled in and may be changed.
Working copies especially: they are ordinary GeoPackages, so a user who
wants them somewhere reachable by other tools should be able to say so.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from qgis.gui import QgsFileWidget, QgsOptionsPageWidget, QgsOptionsWidgetFactory
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QFormLayout, QLabel, QVBoxLayout

from ..core.i18n import _
from ..qgis_io import settings as settings_mod

PAGE_OBJECT_NAME = "icebergToolkitOptions"
_ICON = Path(__file__).resolve().parent.parent / "icon.svg"


def _folder_widget(parent: Any, path: str) -> QgsFileWidget:
    widget = QgsFileWidget(parent)
    widget.setStorageMode(QgsFileWidget.StorageMode.GetDirectory)
    widget.setFilePath(path)
    return widget


def _note(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setEnabled(False)
    return label


class SettingsPage(QgsOptionsPageWidget):
    """The plugin's own page in Settings > Options."""

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.setObjectName(PAGE_OBJECT_NAME)
        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.catalog_widget = _folder_widget(self, settings_mod.local_catalog_dir())
        form.addRow(_("My Catalog folder"), self.catalog_widget)
        form.addRow(
            "",
            _note(
                _(
                    "Where the tables you add yourself are recorded. It is a real "
                    "Iceberg catalog - a folder of JSON files - so other tools can "
                    "read it, and you can publish it as it stands."
                )
            ),
        )

        self.working_widget = _folder_widget(self, settings_mod.working_copy_dir())
        form.addRow(_("Working copies folder"), self.working_widget)
        form.addRow(
            "",
            _note(
                _(
                    "Adding a table copies its rows into a GeoPackage here. These "
                    "are ordinary GeoPackages: open them in anything you like."
                )
            ),
        )

        self.cli_widget = QgsFileWidget(self)
        self.cli_widget.setStorageMode(QgsFileWidget.StorageMode.GetFile)
        self.cli_widget.setFilePath(settings_mod.duckdb_cli_path())
        form.addRow(_("DuckDB CLI path (optional)"), self.cli_widget)

        layout.addLayout(form)
        layout.addStretch()

    def apply(self) -> None:
        """Write the page back to settings. QGIS calls this on OK/Apply.

        An emptied folder box means "use the default" rather than "use
        the current directory", which is why the stored value is allowed
        to be empty and resolved on read.
        """
        settings_mod.set_local_catalog_dir(self.catalog_widget.filePath().strip())
        settings_mod.set_working_copy_dir(self.working_widget.filePath().strip())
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
