# Vendoring Iceberg Toolkit into another plugin

This plugin is not published as an installable library: it is a QGIS
plugin, loaded from a profile's `python/plugins/` directory, and `core/`
and `qgis_io/` are not on PyPI. A different plugin that wants the same
Iceberg metadata, planning, and layer code, without depending on Iceberg Toolkit
being installed, copies those two packages into its own tree instead. No
plugin currently does this; this page describes how one would.

## What to copy

Copy only `iceberg_toolkit/core/` and `iceberg_toolkit/qgis_io/`, into
`_vendor/iceberg_toolkit/` inside your own plugin's package, keeping the
same two-directory layout:

```
your_plugin/
  _vendor/
    iceberg_toolkit/
      __init__.py      # empty; see below
      core/
      qgis_io/
```

Leave out `gui/`, `api.py`, `plugin.py`, and `iceberg_toolkit/__init__.py`
(its `classFactory` is this plugin's own QGIS entry point, not something a
vendored copy needs). Put an empty `__init__.py` at
`_vendor/iceberg_toolkit/__init__.py` in its place, so the two packages
import as `your_plugin._vendor.iceberg_toolkit.core` and
`your_plugin._vendor.iceberg_toolkit.qgis_io`.

Every import inside `core/` and `qgis_io/` is relative (`from .core...`,
`from ..core...`), so the copy keeps working once the directory layout
above is preserved; nothing needs rewriting. `qgis_io/` never imports
`gui/`, so nothing pulls that package in by accident.

`core/` is standard-library-only; `qgis_io/` needs PyQGIS and Qt, so your
plugin needs at least the QGIS version this project does
(`qgisMinimumVersion=3.34`) to use it.

## Copy from a tag, never from `main`

Take the copy from a released tag (`v<version>`, e.g. `v0.1.0`), not from
`main`. A tag is the only point where `metadata.txt`'s version,
`pyproject.toml`'s version, and a `CHANGELOG.md` entry are guaranteed to
agree (`tests/core/test_package.py::test_versions_agree` enforces this on
every commit to this repository, but says nothing about an untagged commit
in a fork or a local checkout). Record the tag you copied from in a comment
at the top of each copied file or in your own `NOTICE`, so a later update
can diff against the same point.

## Keys to pass

Every settings key and layer-property key this code touches is a function
parameter with a default, so that two copies, this plugin's own and your
vendored one, don't collide inside the same QGIS profile:

- `property_key`, on every function that reads or writes the layer
  custom-properties that remember a layer's table, snapshot, and scope.
  Pass your own layer custom-property key prefix, distinct from the
  toolkit's own default (`"iceberg_toolkit/"`). Use the
  same prefix everywhere: a layer saved under the default prefix, then
  checked by your copy under your own prefix, will not be recognised and
  will not restore when the project reopens.

- `qgis_io.settings.connections(...)` / `save_connection(...)` /
  `remove_connection(...)`, which take a `group`: pass your own
  `QgsSettings` group, distinct from the toolkit's own default,
  `qgis_io.settings.CONNECTIONS_GROUP` (`"connections/iceberg/items"`), so
  your saved connections don't appear as Iceberg Toolkit's, or vice versa,
  if both are installed in the same profile. Note that this default sits
  where QGIS keeps its own providers' connections rather than under the
  plugin's settings root, which is deliberate - a user looking for their
  catalogs finds them beside their PostGIS ones.
- `qgis_io.settings.local_catalog_dir(...)` /
  `working_copy_dir(...)` and their setters, which take a `root`: a
  vendored copy should keep its own folders, or two plugins will write
  working copies and catalog entries over each other.

`iceberg_toolkit/api.py` forwards none of these keys: it is this plugin's
own entry point, always using the defaults, and it is not part of the
vendored surface (the section above leaves it out of the copy). Call the
`qgis_io` functions directly from your own plugin, with your own keys.

## Translations

`core.i18n` is a small `gettext` wrapper that keeps its current language
and catalog in a module-level `State`. A vendored copy lives at a different
import path (`your_plugin._vendor.iceberg_toolkit.core.i18n`, not
`iceberg_toolkit.core.i18n`), so it has its own `State`, independent of the
real plugin's, even when both are loaded in the same QGIS session.

Route its translations the same way this project's own `set_language` does:
compile your own catalog for the `messages` domain under a locale directory
you control, then call

```python
from your_plugin._vendor.iceberg_toolkit.core import i18n

i18n.use(your_translation, your_language_code)
```

from your plugin's own locale-switching code, where `your_translation` is a
`gettext.NullTranslations` (or subclass) built from your catalog. Do not
call `use` on the top-level `iceberg_toolkit.core.i18n` unless your plugin
is Iceberg Toolkit itself; that module belongs to this plugin's own
translation state.

## Licence

Both packages are Apache-2.0. Keep the "Adapted from portolan-registry-qgis
(Apache-2.0)" comment already under each copied file's docstring, and add
your own line noting that the file is also adapted from iceberg-toolkit
(Apache-2.0) and from which tag, the same way this project's own `NOTICE`
and per-file comments credit portolan-registry-qgis.

## Updating later

Re-copy from a newer tag when you want a fix or a feature from it. Diff
your own `property_key=` and `root=` call sites against the new copy each
time: a later version is free to add parameters, and a default that
changes between tags would otherwise change your plugin's behaviour
silently.
