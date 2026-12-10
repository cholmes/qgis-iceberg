"""Save catalog connections to a file, and load them back.

QGIS offers this on every database provider's Browser root, so that a
team can be handed a file rather than a URI to retype. Its own dialog
dispatches on a closed list of root elements and has no hook for a
plugin, so this is the same affordance in our own file, borrowing the
wording users already know.

A token is withheld unless the user asks for it, because the whole point
of the file is to be passed around. The proper answer is QgsAuthManager,
which would let an export name a credential without carrying it; until
then, the checkbox says what it will do.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from ..core import connections as conn
from ..core.i18n import _
from ..qgis_io import registry

if TYPE_CHECKING:
    from qgis.PyQt.QtWidgets import QWidget

_FILTER = "XML files (*.xml *.XML)"  # i18n: skip - a file filter QGIS reuses verbatim


def _chosen(
    parent: QWidget | None, connections: tuple[conn.Connection, ...]
) -> tuple[tuple[conn.Connection, ...], bool] | None:
    """Pick which connections to export, and whether to include tokens."""
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtWidgets import (
        QCheckBox,
        QDialog,
        QDialogButtonBox,
        QLabel,
        QListWidget,
        QListWidgetItem,
        QVBoxLayout,
    )

    box = QDialog(parent)
    box.setWindowTitle(_("Save connections to file"))
    layout = QVBoxLayout(box)
    layout.addWidget(QLabel(_("Select connections to export")))
    listing = QListWidget()
    listing.setMinimumWidth(360)
    for connection in connections:
        row = QListWidgetItem(connection.name)
        row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        row.setCheckState(Qt.CheckState.Checked)
        listing.addItem(row)
    layout.addWidget(listing)
    credentials = QCheckBox(_("Include credentials (the file will contain tokens in plain text)"))
    credentials.setChecked(False)
    layout.addWidget(credentials)
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    buttons.accepted.connect(box.accept)
    buttons.rejected.connect(box.reject)
    layout.addWidget(buttons)
    if box.exec() != QDialog.DialogCode.Accepted:
        return None
    picked = tuple(
        connection
        for index, connection in enumerate(connections)
        if listing.item(index).checkState() == Qt.CheckState.Checked
    )
    return picked, credentials.isChecked()


def save_connections(parent: QWidget | None) -> bool:
    """Write chosen connections to a file. True when one was written."""
    from qgis.PyQt.QtWidgets import QFileDialog, QMessageBox

    # The user's own catalog is a path on this machine, so it would mean
    # nothing to whoever receives the file.
    shareable = tuple(
        found for found in registry.all_connections() if found.name != conn.MY_CATALOG
    )
    if not shareable:
        QMessageBox.information(
            parent,
            _("Save connections to file"),
            _("There are no catalog connections to export yet."),
        )
        return False
    answer = _chosen(parent, shareable)
    if answer is None:
        return False
    picked, with_credentials = answer
    if not picked:
        return False
    name, _unused = QFileDialog.getSaveFileName(parent, _("Save connections to file"), "", _FILTER)
    if not name:
        return False
    path = Path(name)
    if not path.suffix:
        path = path.with_suffix(".xml")
    text = conn.to_exchange_xml(picked, with_credentials=with_credentials)
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as error:
        QMessageBox.warning(
            parent,
            _("Save connections to file"),
            _("Could not write {path}: {error}").format(path=path, error=error),
        )
        return False
    return True


def load_connections(parent: QWidget | None) -> bool:
    """Read connections from a file. True when anything was added."""
    from qgis.PyQt.QtWidgets import QFileDialog, QMessageBox

    name, _unused = QFileDialog.getOpenFileName(
        parent, _("Load connections from file"), "", _FILTER
    )
    if not name:
        return False
    try:
        text = Path(name).read_text(encoding="utf-8")
    except OSError as error:
        QMessageBox.warning(
            parent,
            _("Load connections from file"),
            _("Could not read {path}: {error}").format(path=name, error=error),
        )
        return False
    try:
        found = conn.from_exchange_xml(text)
    except conn.ExchangeError:
        # Refusing another provider's file by its root element is what
        # QGIS does: a partial import that looks successful is worse.
        QMessageBox.warning(
            parent,
            _("Load connections from file"),
            _("The file is not an Iceberg connections exchange file."),
        )
        return False
    if not found:
        QMessageBox.information(
            parent,
            _("Load connections from file"),
            _("That file holds no connections."),
        )
        return False
    return _merge(parent, found)


def _merge(parent: QWidget | None, found: tuple[conn.Connection, ...]) -> bool:
    """Save loaded connections, asking before replacing one by name."""
    from qgis.PyQt.QtWidgets import QMessageBox

    taken = set(registry.names())
    added = 0
    overwrite_all = False
    for connection in found:
        if connection.name in taken and not overwrite_all:
            answer = QMessageBox.question(
                parent,
                _("Load connections from file"),
                _("A connection called <b>{name}</b> already exists. Replace it?").format(
                    name=connection.name
                ),
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.YesToAll
                | QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.No:
                continue
            if answer == QMessageBox.StandardButton.YesToAll:
                overwrite_all = True
        registry.save(connection)
        added += 1
    return added > 0
