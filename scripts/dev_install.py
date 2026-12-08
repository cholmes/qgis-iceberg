"""Symlink the plugin into the QGIS profiles on this machine.

Run ``python scripts/dev_install.py`` and reload with the Plugin Reloader
plugin. An existing real install is backed up beside itself.
"""

from __future__ import annotations

import sys
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "iceberg_toolkit"

PROFILE_ROOTS = [
    Path.home() / "Library/Application Support/QGIS/QGIS3/profiles/default",
    Path.home() / "Library/Application Support/QGIS/QGIS4/profiles/default",
    Path.home() / ".local/share/QGIS/QGIS3/profiles/default",
    Path.home() / ".local/share/QGIS/QGIS4/profiles/default",
]


def main() -> int:
    """Link the package into every QGIS profile that exists."""
    linked = 0
    for root in PROFILE_ROOTS:
        if not root.is_dir():
            continue
        plugins = root / "python" / "plugins"
        plugins.mkdir(parents=True, exist_ok=True)
        target = plugins / "iceberg_toolkit"
        if target.is_symlink():
            target.unlink()
        elif target.exists():
            backup = target.with_name("iceberg_toolkit.bak")
            print(f"backing up real install to {backup}")
            target.rename(backup)
        target.symlink_to(PACKAGE)
        print(f"linked {target}")
        linked += 1
    if not linked:
        print("no QGIS profile found", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
