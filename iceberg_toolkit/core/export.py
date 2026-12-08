"""Export: the SQL and checks that write an Iceberg v3 table.

The write itself is one DuckDB statement -
``COPY (SELECT ...) TO 'dir' (FORMAT iceberg, "format-version" 3, ...)``
- which runs through the plugin's Runner on either backend, in-process
or the CLI sidecar. That matters: geoparquet-io's write_iceberg_table
drives an in-process connection, which macOS QGIS cannot have, so this
module builds the same statement (and borrows gpio's refusal checks)
for the Runner instead. Spike findings behind the design, 2026-12-08:
the written data files carry the schema's field ids; the GeoPackage
SRS flows through ST_Read into the Iceberg geometry type; the
compression property works.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

from .errors import IcebergToolkitError
from .query import sql_str

CODECS = ("zstd", "snappy", "gzip", "lz4", "uncompressed")
DEFAULT_CODEC = "zstd"


class ExportError(IcebergToolkitError):
    """An export cannot run; the message says why."""


def require_local_dir(output_dir: str) -> Path:
    """The output as a local path; a remote URL or empty text refuses.

    Relocation and upload are later steps; the write itself is local
    only, the same rule gpio's writer enforces.
    """
    text = output_dir.strip()
    if not text:
        raise ExportError("choose an output folder for the table")
    if urlparse(text).scheme in ("http", "https", "s3", "gs", "az"):
        raise ExportError("the table is written locally first; give a local folder")
    return Path(text)


def require_writable_target(output_dir: str, *, overwrite: bool) -> Path:
    """The checked output directory for a new table.

    An existing directory refuses unless ``overwrite`` is set, and even
    then only when it looks like an Iceberg table (it has a
    ``metadata`` child) or is empty - so a typo cannot delete a home
    directory, the guard gpio's writer taught.
    """
    path = require_local_dir(output_dir)
    if not path.exists():
        return path
    if not path.is_dir():
        raise ExportError(f"{path} exists and is not a directory")
    contents = list(path.iterdir())
    if not contents:
        return path
    if not overwrite:
        raise ExportError(f"{path} already exists; tick Overwrite to replace it")
    if not (path / "metadata").is_dir():
        raise ExportError(
            f"{path} holds something that is not an Iceberg table; refusing to replace it"
        )
    return path


def copy_iceberg_sql(
    gpkg_path: str,
    layer_name: str,
    output_dir: str,
    codec: str = DEFAULT_CODEC,
) -> str:
    """The COPY that writes ``gpkg_path``'s layer as an Iceberg v3 table."""
    if codec not in CODECS:
        raise ExportError(f"unknown compression codec {codec!r}; one of {', '.join(CODECS)}")
    select = f"SELECT * FROM ST_Read({sql_str(gpkg_path)}, layer={sql_str(layer_name)})"  # noqa: S608 # nosec B608
    options = 'FORMAT iceberg, "format-version" 3'
    if codec != "snappy":  # snappy is the writer's own default
        options += f', "write.parquet.compression-codec" {sql_str(codec)}'
    return f"COPY ({select}) TO {sql_str(output_dir)} ({options})"


def written_metadata_path(output_dir: str) -> Path:
    """The metadata.json the write left behind.

    Raises:
        ExportError: No metadata document is there - the write failed
            in a way the COPY did not report.
    """
    found = sorted((Path(output_dir) / "metadata").glob("*.metadata.json"))
    if not found:
        raise ExportError(f"no metadata.json under {output_dir}; the write did not finish")
    return found[-1]


__all__ = [  # noqa: RUF022
    "CODECS",
    "DEFAULT_CODEC",
    "ExportError",
    "require_local_dir",
    "require_writable_target",
    "copy_iceberg_sql",
    "written_metadata_path",
]
