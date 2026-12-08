"""Find a DuckDB >= 2.0 this QGIS can actually use.

Two backends exist, probed in order:

1. **In-process**: ``import duckdb`` inside QGIS's Python. Works on
   Windows and Linux. On macOS the official QGIS 4.x build's hardened
   runtime refuses wheels not signed with QGIS's own team id, so the
   import raises ImportError there (see
   docs/specs/2026-12-08-iceberg-toolkit-design.md, finding 1).
2. **CLI sidecar**: the official ``duckdb`` command-line binary, run as a
   subprocess. The user points the plugin at one, or the plugin finds it
   on PATH. It must be >= 2.0: older ones cannot read Iceberg v3 geometry.

Nothing here imports Qt widgets; the GUI asks :func:`probe` and shows
what it says.
"""

from __future__ import annotations

import re
import shutil
import subprocess  # nosec B404 - the sidecar is the point
from dataclasses import dataclass

from ..core.errors import IcebergToolkitError
from . import settings as settings_mod

MIN_VERSION = (2, 0, 0)


class NoBackendError(IcebergToolkitError):
    """No usable DuckDB was found; the message says what to install."""


@dataclass(frozen=True)
class Backend:
    """A way to run DuckDB SQL."""

    kind: str  # "inprocess" | "cli"
    version: tuple[int, ...]
    cli_path: str = ""


def parse_version(text: str) -> tuple[int, ...]:
    """Read a version such as "2.0.1" or "v2.0.1 (...)" into a tuple."""
    match = re.search(r"v?(\d+)\.(\d+)(?:\.(\d+))?", text)
    if not match:
        return ()
    return tuple(int(part) for part in match.groups() if part is not None)


def dotted(version: tuple[int, ...]) -> str:
    """A version tuple back as text, "2.0.1"-style."""
    return ".".join(str(part) for part in version)


def probe_inprocess(too_old: list[str] | None = None) -> Backend | None:
    """The in-process backend, when duckdb imports and is new enough.

    Args:
        too_old: When given, a found-but-outdated duckdb is described
            into it so the error message can name it.
    """
    try:
        import duckdb
    except ImportError:
        return None
    version = parse_version(duckdb.__version__)
    if version < MIN_VERSION:
        if too_old is not None and version:
            too_old.append(f"the duckdb {dotted(version)} Python package")
        return None
    return Backend(kind="inprocess", version=version)


def cli_version(path: str) -> tuple[int, ...]:
    """The version of the duckdb CLI at ``path``, or () when it won't run."""
    try:
        done = subprocess.run(  # noqa: S603 # nosec B603 - fixed args, no shell
            [path, "--version"], capture_output=True, text=True, timeout=15, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return ()
    return parse_version(done.stdout or "")


def probe_cli(
    configured: str = "", managed: str = "", too_old: list[str] | None = None
) -> Backend | None:
    """The CLI backend: the configured path, the plugin-installed one, then PATH.

    Args:
        configured: The path the user set in settings, when any.
        managed: The binary the plugin itself installed, when any.
        too_old: When given, found-but-outdated binaries are described
            into it so the error message can name them.
    """
    candidates = [path for path in (configured, managed) if path]
    found = shutil.which("duckdb")
    if found:
        candidates.append(found)
    for candidate in candidates:
        version = cli_version(candidate)
        if version >= MIN_VERSION:
            return Backend(kind="cli", version=version, cli_path=candidate)
        if too_old is not None and version:
            too_old.append(f"duckdb {dotted(version)} at {candidate}")
    return None


def probe(root: str = settings_mod.ROOT) -> Backend:
    """The backend scans run on.

    Raises:
        NoBackendError: Neither backend works; the message tells the user
            what to install or configure.
    """
    too_old: list[str] = []
    backend = probe_inprocess(too_old)
    if backend is not None:
        return backend
    from . import duckdb_install

    backend = probe_cli(
        settings_mod.duckdb_cli_path(root), duckdb_install.managed_cli_path(), too_old
    )
    if backend is not None:
        return backend
    needed = dotted(MIN_VERSION[:2])
    found = (
        f"Found {' and '.join(too_old)}, but this plugin needs {needed} or newer. "
        if too_old
        else ""
    )
    raise NoBackendError(
        f"No DuckDB {needed} or newer found. {found}"
        "Choose Install DuckDB to set one up automatically, or install "
        "the duckdb command-line binary from duckdb.org and set its path "
        "in the Iceberg Toolkit settings."
    )
