"""Build the SQL that diffs two snapshots of one Iceberg table.

The diff is primary-key based: a row is *added* when its key exists only
in the new snapshot, *removed* when only in the old one, and *changed*
when it exists in both with any compared column differing (geometry
included, byte-wise). Phase 3's commit dialog reuses this engine with the
working copy standing in for the new snapshot.

Everything here returns strings for the same DuckDB session
:mod:`.query` sets up; the builders quote every value.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import IcebergToolkitError
from .query import sql_ident, sql_str

ADDED = "added"
REMOVED = "removed"
CHANGED = "changed"


class DiffError(IcebergToolkitError):
    """The diff cannot be expressed, usually for want of a primary key."""


@dataclass(frozen=True)
class DiffSpec:
    """One diff of one table between two snapshots.

    Args:
        metadata_url: The table's metadata.json, local path or URL.
        old_snapshot_id: The snapshot the diff reads as "before".
        new_snapshot_id: The snapshot the diff reads as "after".
        key_columns: The primary key that identifies a row across
            snapshots. Must not be empty.
        compare_columns: The non-key columns whose difference makes a row
            *changed*. Empty means key-presence only: no row is changed.
    """

    metadata_url: str
    old_snapshot_id: int
    new_snapshot_id: int
    key_columns: tuple[str, ...]
    compare_columns: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a spec no diff can be built from."""
        if not self.key_columns:
            raise DiffError("a diff needs at least one key column")
        overlap = set(self.key_columns) & set(self.compare_columns)
        if overlap:
            raise DiffError(f"key columns repeated in compare columns: {sorted(overlap)}")


def _scan(spec: DiffSpec, snapshot_id: int) -> str:
    return f"iceberg_scan({sql_str(spec.metadata_url)}, snapshot_from_id={snapshot_id:d})"


def _keys(spec: DiffSpec) -> str:
    return ", ".join(sql_ident(column) for column in spec.key_columns)


def _columns(spec: DiffSpec) -> str:
    return ", ".join(sql_ident(column) for column in spec.key_columns + spec.compare_columns)


def _side(spec: DiffSpec, snapshot_id: int) -> str:
    return f"SELECT {_columns(spec)} FROM {_scan(spec, snapshot_id)}"  # noqa: S608 # nosec B608


def _differs(spec: DiffSpec) -> str:
    return " OR ".join(
        f"o.{sql_ident(column)} IS DISTINCT FROM n.{sql_ident(column)}"
        for column in spec.compare_columns
    )


def added_sql(spec: DiffSpec) -> str:
    """Rows of the new snapshot whose key the old one does not have."""
    return (
        f"SELECT n.* FROM ({_side(spec, spec.new_snapshot_id)}) n "  # noqa: S608 # nosec B608 - every name and value is quoted above
        f"ANTI JOIN ({_side(spec, spec.old_snapshot_id)}) o USING ({_keys(spec)})"
    )


def removed_sql(spec: DiffSpec) -> str:
    """Rows of the old snapshot whose key the new one does not have."""
    return (
        f"SELECT o.* FROM ({_side(spec, spec.old_snapshot_id)}) o "  # noqa: S608 # nosec B608
        f"ANTI JOIN ({_side(spec, spec.new_snapshot_id)}) n USING ({_keys(spec)})"
    )


def changed_sql(spec: DiffSpec, side: str = "new") -> str:
    """Rows present in both snapshots with any compared column differing.

    ``side`` picks which version of the row comes back: "new" (default)
    or "old".
    """
    if side not in ("new", "old"):
        raise DiffError(f"side must be 'new' or 'old', not {side!r}")
    if not spec.compare_columns:
        return f"SELECT n.* FROM ({_side(spec, spec.new_snapshot_id)}) n WHERE false"  # noqa: S608 # nosec B608 - no compare columns: nothing changes
    keep = "n" if side == "new" else "o"
    return (
        f"SELECT {keep}.* FROM ({_side(spec, spec.new_snapshot_id)}) n "  # noqa: S608 # nosec B608
        f"JOIN ({_side(spec, spec.old_snapshot_id)}) o USING ({_keys(spec)}) "
        f"WHERE {_differs(spec)}"
    )


def summary_sql(spec: DiffSpec) -> str:
    """One row of counts: (added, removed, changed).

    The two sides are materialized CTEs: DuckDB 2.0 mis-binds a FULL JOIN
    of two ``iceberg_scan`` subqueries when the join's filters compare
    more than one column ("combining JOIN type must be INNER or LEFT for
    a LATERAL reference"); materializing the sides first avoids it.
    """
    first_key = sql_ident(spec.key_columns[0])
    on = " AND ".join(
        f"n.{sql_ident(column)} = o.{sql_ident(column)}" for column in spec.key_columns
    )
    changed = f"o.{first_key} IS NOT NULL AND n.{first_key} IS NOT NULL"
    if spec.compare_columns:
        changed += f" AND ({_differs(spec)})"
    else:
        changed += " AND false"
    return (
        f"WITH n AS MATERIALIZED ({_side(spec, spec.new_snapshot_id)}), "  # noqa: S608 # nosec B608
        f"o AS MATERIALIZED ({_side(spec, spec.old_snapshot_id)}) "
        "SELECT "
        f"count(*) FILTER (o.{first_key} IS NULL) AS added, "
        f"count(*) FILTER (n.{first_key} IS NULL) AS removed, "
        f"count(*) FILTER ({changed}) AS changed "
        f"FROM n FULL JOIN o ON {on}"
    )


def copy_diff_gpkg_sql(select: str, gpkg_path: str, layer_name: str, srs: str | None) -> str:
    """The COPY that writes one diff SELECT into a GeoPackage layer."""
    options = ["FORMAT GDAL", "DRIVER 'GPKG'", f"LAYER_NAME {sql_str(layer_name)}"]
    if srs:
        options.append(f"SRS {sql_str(srs)}")
    return f"COPY ({select}) TO {sql_str(gpkg_path)} ({', '.join(options)})"


KEY_GUESSES = ("id", "fid", "gid", "uuid", "key", "osm_id")


def guess_key_columns(
    identifier_names: tuple[str, ...], column_names: tuple[str, ...]
) -> tuple[str, ...]:
    """The key columns a diff should join on, or () when there is no good guess.

    The schema's identifier fields win; otherwise a conventional id column
    present in the table. The caller asks the user when this comes back empty.
    """
    if identifier_names:
        return identifier_names
    by_lower = {name.lower(): name for name in column_names}
    for guess in KEY_GUESSES:
        if guess in by_lower:
            return (by_lower[guess],)
    return ()


def comparable_columns(
    old_names: tuple[str, ...], new_names: tuple[str, ...], key_columns: tuple[str, ...]
) -> tuple[str, ...]:
    """The non-key columns present in both snapshots' schemas, in new-schema order.

    Time travel reads each snapshot with its own schema, so a column one
    side lacks cannot be compared (or even selected) on that side.
    """
    old = set(old_names)
    keys = set(key_columns)
    return tuple(name for name in new_names if name in old and name not in keys)
