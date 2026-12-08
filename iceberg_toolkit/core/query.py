"""Build the SQL that reads an Iceberg table into a local GeoPackage.

Everything here returns strings for a DuckDB >= 2.0 session with the
``iceberg``, ``httpfs``, and ``spatial`` extensions loaded. The builders
quote every value; callers never splice text into SQL themselves.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import IcebergToolkitError


class QueryError(IcebergToolkitError):
    """A scan asks for something the planner cannot express."""


@dataclass(frozen=True)
class BBox:
    """A rectangle in the layer's own CRS, lon/lat order for geographic."""

    xmin: float
    ymin: float
    xmax: float
    ymax: float


@dataclass(frozen=True)
class ScanSpec:
    """One read of one table, pinned to a snapshot.

    Args:
        metadata_url: The table's metadata.json, local path or URL.
        snapshot_id: The snapshot to read; None reads the current one.
        geometry_column: The geometry column bbox filtering tests against.
        columns: The columns to keep; empty keeps them all.
        exclude_columns: Columns to drop, such as a bbox covering struct
            that GDAL cannot write.
        bbox: Keep only rows whose geometry intersects this rectangle.
        limit: Keep at most this many rows; None keeps them all.
    """

    metadata_url: str
    snapshot_id: int | None = None
    geometry_column: str = "geometry"
    columns: tuple[str, ...] = ()
    exclude_columns: tuple[str, ...] = ()
    bbox: BBox | None = None
    limit: int | None = None


def sql_str(value: str) -> str:
    """Return ``value`` as a single-quoted SQL string literal."""
    return "'" + value.replace("'", "''") + "'"


def sql_ident(name: str) -> str:
    """Return ``name`` as a double-quoted SQL identifier."""
    if "\x00" in name:
        raise QueryError("a column name must not hold a NUL byte")
    return '"' + name.replace('"', '""') + '"'


def scan_source(spec: ScanSpec) -> str:
    """The iceberg_scan call that reads the spec's table and snapshot."""
    args = [sql_str(spec.metadata_url)]
    if spec.snapshot_id is not None:
        args.append(f"snapshot_from_id={spec.snapshot_id:d}")
    return f"iceberg_scan({', '.join(args)})"


def select_sql(spec: ScanSpec) -> str:
    """The SELECT that reads the spec's rows."""
    if spec.columns:
        head = ", ".join(sql_ident(column) for column in spec.columns)
    elif spec.exclude_columns:
        excluded = ", ".join(sql_ident(column) for column in spec.exclude_columns)
        head = f"* EXCLUDE ({excluded})"
    else:
        head = "*"
    sql = f"SELECT {head} FROM {scan_source(spec)}"  # noqa: S608 # nosec B608 - quoted above
    if spec.bbox is not None:
        geom = sql_ident(spec.geometry_column)
        box = spec.bbox
        envelope = f"ST_MakeEnvelope({box.xmin!r}, {box.ymin!r}, {box.xmax!r}, {box.ymax!r})"
        sql += f" WHERE ST_Intersects({geom}, {envelope})"
    if spec.limit is not None:
        if spec.limit < 0:
            raise QueryError("a row limit cannot be negative")
        sql += f" LIMIT {spec.limit:d}"
    return sql


def count_sql(spec: ScanSpec) -> str:
    """A COUNT(*) over the same rows :func:`select_sql` would read."""
    return f"SELECT count(*) FROM ({select_sql(spec)})"  # noqa: S608 # nosec B608


def copy_gpkg_sql(spec: ScanSpec, gpkg_path: str, layer_name: str, srs: str | None) -> str:
    """The COPY that writes the spec's rows into a GeoPackage.

    Args:
        spec: What to read.
        gpkg_path: The file to write. DuckDB creates or replaces it.
        layer_name: The layer inside the GeoPackage.
        srs: The CRS GDAL records, such as "EPSG:4326"; None records none.
    """
    options = [
        "FORMAT GDAL",
        "DRIVER 'GPKG'",
        f"LAYER_NAME {sql_str(layer_name)}",
    ]
    if srs:
        options.append(f"SRS {sql_str(srs)}")
    return f"COPY ({select_sql(spec)}) TO {sql_str(gpkg_path)} ({', '.join(options)})"


def session_setup_sql() -> tuple[str, ...]:
    """The statements that ready a fresh DuckDB session for a scan."""
    return (
        "INSTALL iceberg",
        "LOAD iceberg",
        "INSTALL httpfs",
        "LOAD httpfs",
        "INSTALL spatial",
        "LOAD spatial",
        "SET geometry_always_xy = true",
    )
