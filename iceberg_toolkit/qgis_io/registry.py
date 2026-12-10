"""The user's catalogs: what is saved, and what a fresh profile starts with.

One place answers "which catalogs are there?", so the Browser panel and
the data-source widget cannot disagree. It also handles the two things
that happen once per profile: seeding the public test catalogs plus the
user's own, and carrying forward the two settings shapes v0.2 wrote.
"""

from __future__ import annotations

from pathlib import Path

from ..core import connections as conn
from ..core import legacy
from . import localcat_store
from . import settings as settings_mod


def local_catalog() -> conn.Connection:
    """The user's own catalog, wherever they have pointed it.

    Built fresh from the setting each time rather than stored, so moving
    the folder in Settings takes effect without anything to migrate.
    """
    return conn.Connection(
        name=conn.MY_CATALOG,
        kind=conn.KIND_STATIC,
        uri=settings_mod.local_catalog_dir(),
        owned=True,
    )


def all_connections() -> tuple[conn.Connection, ...]:
    """Every catalog to show, the user's own first.

    The user's own catalog always leads, because it is the one they can
    put things into. Its folder is created on demand, so a profile that
    has never used it shows an empty catalog rather than an error.
    """
    saved = settings_mod.connections()
    if not saved:
        _install_defaults()
        saved = settings_mod.connections()
    mine = local_catalog()
    others = tuple(found for found in saved if found.name != mine.name)
    return (_with_hidden(mine, saved), *others)


def _with_hidden(mine: conn.Connection, saved: tuple[conn.Connection, ...]) -> conn.Connection:
    """The local catalog, carrying whatever the user has hidden in it."""
    for found in saved:
        if found.name == mine.name:
            return conn.Connection(
                name=mine.name,
                kind=mine.kind,
                uri=mine.uri,
                owned=True,
                hidden=found.hidden,
            )
    return mine


def _install_defaults() -> None:
    """Seed a profile that has none: the user's own, then the public ones.

    Anything v0.2 saved is carried over first, so an upgrade keeps its
    catalogs and its hand-added tables and still gains the new defaults.
    """
    migrated = _migrate()
    settings_mod.save_connection(local_catalog())
    taken = {conn.MY_CATALOG, *(found.name for found in migrated)}
    for connection in migrated:
        settings_mod.save_connection(connection)
    for connection in conn.seeded():
        if connection.name not in taken:
            settings_mod.save_connection(connection)


def _migrate() -> tuple[conn.Connection, ...]:
    """Read v0.2's two settings keys, once, and clear them.

    Old saved catalogs become connections. Old "preset tabs" of table
    URLs become namespaces in the user's own catalog, with each preset
    registered there - which is what those tabs always were.
    """
    catalogs_text = settings_mod.legacy_catalogs_text()
    presets_text = settings_mod.legacy_preset_tabs_text()
    if presets_text:
        _register_legacy(legacy.preset_tables(presets_text))
    settings_mod.clear_legacy_keys()
    return legacy.catalogs(catalogs_text) if catalogs_text else ()


def _register_legacy(tables: tuple[legacy.LegacyTable, ...]) -> None:
    """Put the old preset tables into the user's own catalog."""
    if not tables:
        return
    root = Path(settings_mod.local_catalog_dir())
    for table in tables:
        try:
            localcat_store.register(root, (table.namespace,), table.title, table.url)
        except localcat_store.StoreError:
            # A duplicate or an unwritable folder costs that one entry.
            # Losing a bookmark is not worth failing an upgrade over.
            continue


def ensure_local_catalog() -> Path:
    """The user's catalog folder, made a catalog if it is not one yet."""
    root = Path(settings_mod.local_catalog_dir())
    localcat_store.initialize(root)
    return root


def save(connection: conn.Connection) -> None:
    """Save or replace one connection."""
    settings_mod.save_connection(connection)


def remove(name: str) -> None:
    """Forget one connection. The user's own catalog cannot be removed."""
    if name != conn.MY_CATALOG:
        settings_mod.remove_connection(name)


def names() -> tuple[str, ...]:
    """Every connection name in use, for rejecting a duplicate."""
    return tuple(found.name for found in all_connections())


def unique_name(wanted: str) -> str:
    """``wanted``, or the next free variation of it.

    Names are identities here, as they are for every other QGIS
    provider, so two connections may not share one.
    """
    taken = set(names())
    if wanted not in taken:
        return wanted
    number = 2
    while f"{wanted} ({number})" in taken:
        number += 1
    return f"{wanted} ({number})"
