"""Stdlib-only core: Iceberg metadata reading, planning, and diff logic.

Everything in this package imports only the standard library, so it runs
outside QGIS and can be vendored by sibling plugins (see docs/vendoring.md).
"""

from __future__ import annotations
