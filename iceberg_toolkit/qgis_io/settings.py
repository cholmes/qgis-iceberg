"""Every QgsSettings key and layer custom-property key, in one place.

Vendoring contract: every function takes the group or prefix as a
parameter with this plugin's own value as the default, so a vendored copy
can keep its state apart (see docs/vendoring.md).
"""

from __future__ import annotations

from typing import Any

ROOT = "IcebergToolkit"
PROPERTY_PREFIX = "iceberg_toolkit/"

# Layer custom properties, appended to the prefix.
METADATA_URL = "metadata_url"
SNAPSHOT_ID = "snapshot_id"
SCOPE = "scope"


def duckdb_cli_path(root: str = ROOT) -> str:
    """The configured duckdb CLI executable, or empty for undecided."""
    from qgis.core import QgsSettings

    return str(QgsSettings().value(f"{root}/duckdb_cli_path", "") or "")


def set_duckdb_cli_path(path: str, root: str = ROOT) -> None:
    """Remember ``path`` as the duckdb CLI executable."""
    from qgis.core import QgsSettings

    QgsSettings().setValue(f"{root}/duckdb_cli_path", path)


def preset_tabs_text(root: str = ROOT) -> str:
    """The stored preset-tabs JSON, or empty for never saved."""
    from qgis.core import QgsSettings

    return str(QgsSettings().value(f"{root}/preset_tabs", "") or "")


def set_preset_tabs_text(text: str, root: str = ROOT) -> None:
    """Remember the preset-tabs JSON."""
    from qgis.core import QgsSettings

    QgsSettings().setValue(f"{root}/preset_tabs", text)


def catalogs_text(root: str = ROOT) -> str:
    """The stored REST catalog connections JSON, or empty for none."""
    from qgis.core import QgsSettings

    return str(QgsSettings().value(f"{root}/catalogs", "") or "")


def set_catalogs_text(text: str, root: str = ROOT) -> None:
    """Remember the REST catalog connections JSON."""
    from qgis.core import QgsSettings

    QgsSettings().setValue(f"{root}/catalogs", text)


def layer_property(layer: Any, key: str, prefix: str = PROPERTY_PREFIX) -> str:
    """Read this plugin's custom property ``key`` from ``layer``."""
    return str(layer.customProperty(prefix + key, "") or "")


def set_layer_property(layer: Any, key: str, value: str, prefix: str = PROPERTY_PREFIX) -> None:
    """Write this plugin's custom property ``key`` on ``layer``."""
    layer.setCustomProperty(prefix + key, value)
