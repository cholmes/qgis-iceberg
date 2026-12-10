"""Every QgsSettings key and layer custom-property key, in one place.

Vendoring contract: every function takes the group or prefix as a
parameter with this plugin's own value as the default, so a vendored copy
can keep its state apart (see docs/vendoring.md).

Connections live where QGIS puts its newer providers' connections -
``connections/<provider>/items/<name>/<key>`` - rather than under this
plugin's own root, so they read like every other provider's and a user
poking at their settings finds them where they expect. We address that
path with plain QgsSettings instead of the QgsSettingsTree node API,
because the tree's nodes are declared once at import and the vendoring
contract needs the group to stay a parameter.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core import connections as conn

ROOT = "IcebergToolkit"
PROPERTY_PREFIX = "iceberg_toolkit/"

#: Where connections live, QGIS-style, outside this plugin's own root.
CONNECTIONS_GROUP = "connections/iceberg/items"

# Layer custom properties, appended to the prefix.
METADATA_URL = "metadata_url"
SNAPSHOT_ID = "snapshot_id"
SCOPE = "scope"

_FIELDS = ("kind", "uri", "warehouse", "token", "owned", "hidden")


def duckdb_cli_path(root: str = ROOT) -> str:
    """The configured duckdb CLI executable, or empty for undecided."""
    from qgis.core import QgsSettings

    return str(QgsSettings().value(f"{root}/duckdb_cli_path", "") or "")


def set_duckdb_cli_path(path: str, root: str = ROOT) -> None:
    """Remember ``path`` as the duckdb CLI executable."""
    from qgis.core import QgsSettings

    QgsSettings().setValue(f"{root}/duckdb_cli_path", path)


def _plugin_dir(name: str) -> str:
    """A folder of ours under the active QGIS profile."""
    from qgis.core import QgsApplication

    return str(Path(QgsApplication.qgisSettingsDirPath()) / "iceberg_toolkit" / name)


def default_local_catalog_dir() -> str:
    """Where a user's own catalog goes unless they move it."""
    return _plugin_dir("catalog")


def default_working_copy_dir() -> str:
    """Where working copies go unless the user moves them."""
    return _plugin_dir("scratch")


def local_catalog_dir(root: str = ROOT) -> str:
    """The folder holding the user's own catalog."""
    from qgis.core import QgsSettings

    stored = str(QgsSettings().value(f"{root}/local_catalog_dir", "") or "")
    return stored or default_local_catalog_dir()


def set_local_catalog_dir(path: str, root: str = ROOT) -> None:
    """Move the user's own catalog; empty restores the default."""
    from qgis.core import QgsSettings

    QgsSettings().setValue(f"{root}/local_catalog_dir", path.strip())


def working_copy_dir(root: str = ROOT) -> str:
    """The folder holding working-copy GeoPackages.

    Users may point this anywhere, because the copies are ordinary
    GeoPackages and worth reaching from other tools.
    """
    from qgis.core import QgsSettings

    stored = str(QgsSettings().value(f"{root}/working_copy_dir", "") or "")
    return stored or default_working_copy_dir()


def set_working_copy_dir(path: str, root: str = ROOT) -> None:
    """Move the working-copy folder; empty restores the default."""
    from qgis.core import QgsSettings

    QgsSettings().setValue(f"{root}/working_copy_dir", path.strip())


def connections(group: str = CONNECTIONS_GROUP) -> tuple[conn.Connection, ...]:
    """Every saved connection, in the order settings lists them."""
    from qgis.core import QgsSettings

    settings = QgsSettings()
    settings.beginGroup(group)
    names = list(settings.childGroups())
    settings.endGroup()
    found = []
    for name in names:
        settings.beginGroup(f"{group}/{name}")
        fields = {key: str(settings.value(key, "") or "") for key in _FIELDS}
        settings.endGroup()
        found.append(conn.from_fields(name, fields))
    return tuple(found)


def save_connection(connection: conn.Connection, group: str = CONNECTIONS_GROUP) -> None:
    """Write one connection, replacing any of the same name."""
    from qgis.core import QgsSettings

    settings = QgsSettings()
    settings.beginGroup(f"{group}/{connection.name}")
    for key, value in conn.to_fields(connection).items():
        settings.setValue(key, value)
    settings.endGroup()


def remove_connection(name: str, group: str = CONNECTIONS_GROUP) -> None:
    """Forget the connection called ``name``."""
    from qgis.core import QgsSettings

    QgsSettings().remove(f"{group}/{name}")


# -- what v0.2 wrote, read once and then cleared -------------------------


def legacy_catalogs_text(root: str = ROOT) -> str:
    """The old saved-catalogs JSON, or empty when there was none."""
    from qgis.core import QgsSettings

    return str(QgsSettings().value(f"{root}/catalogs", "") or "")


def legacy_preset_tabs_text(root: str = ROOT) -> str:
    """The old preset-tabs JSON, or empty when there was none."""
    from qgis.core import QgsSettings

    return str(QgsSettings().value(f"{root}/preset_tabs", "") or "")


def clear_legacy_keys(root: str = ROOT) -> None:
    """Forget the old keys, so the migration runs once per profile."""
    from qgis.core import QgsSettings

    settings = QgsSettings()
    settings.remove(f"{root}/catalogs")
    settings.remove(f"{root}/preset_tabs")


def layer_property(layer: Any, key: str, prefix: str = PROPERTY_PREFIX) -> str:
    """Read this plugin's custom property ``key`` from ``layer``."""
    return str(layer.customProperty(prefix + key, "") or "")


def set_layer_property(layer: Any, key: str, value: str, prefix: str = PROPERTY_PREFIX) -> None:
    """Write this plugin's custom property ``key`` on ``layer``."""
    layer.setCustomProperty(prefix + key, value)
