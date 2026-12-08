"""Install a DuckDB >= 2.0 the running QGIS can actually use.

Two strategies, picked per platform:

- **pip** (Windows, Linux): install the ``duckdb`` wheel into QGIS's own
  Python, so the fast in-process backend works. Adapted from
  qgis_plugin_gpq_downloader's ``duckdb_setup.py`` (GPL-2.0-or-later;
  relicensed for this plugin by its copyright holder — see the Licensing
  section of docs/specs/2026-12-08-iceberg-toolkit-design.md).
- **download** (macOS always; everywhere else when pip fails): fetch the
  official duckdb CLI binary for this platform from the pinned GitHub
  release, verify its SHA-256 against the checksums recorded below, and
  unpack it into the plugin's own folder. On macOS the official QGIS
  builds' hardened runtime refuses pip-installed wheels outright (design
  doc, finding 1), so the sidecar is the only road there.

Nothing in this module imports QGIS at module level, so it tests
headless; the two functions that need QGIS import it inside.
"""

from __future__ import annotations

import hashlib
import importlib
import platform
import shutil

# Only pip and the just-verified duckdb binary run, never through a shell.
import subprocess  # nosec B404
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import IO, TYPE_CHECKING

from ..core.errors import IcebergToolkitError
from . import duckdb_env

if TYPE_CHECKING:
    from collections.abc import Callable

PIP_SPEC = "duckdb>=2.0.0"

# The CLI release the download strategy installs, with the SHA-256 of
# each asset as published on github.com/duckdb/duckdb/releases.
RELEASE_TAG = "v2.0.1"
ASSETS: dict[tuple[str, str], tuple[str, str]] = {
    ("Darwin", "arm64"): (
        "duckdb-cli-osx-universal.tar.gz",
        "9d6ea079e8c3b5698f559fc64e7e5e43dd21a51e8a618b29b18de4716299ca40",
    ),
    ("Darwin", "amd64"): (
        "duckdb-cli-osx-universal.tar.gz",
        "9d6ea079e8c3b5698f559fc64e7e5e43dd21a51e8a618b29b18de4716299ca40",
    ),
    ("Linux", "amd64"): (
        "duckdb-cli-linux-amd64.tar.gz",
        "b676268be4d39e4e41a904442c9796c9914e645cc085c7505f048f2c992b5eca",
    ),
    ("Linux", "arm64"): (
        "duckdb-cli-linux-arm64.tar.gz",
        "84e37891fcc45c887e30220f51a4914995cd8174139e87f8efd311ac83c956a7",
    ),
    ("Windows", "amd64"): (
        "duckdb-cli-windows-amd64.zip",
        "9df372514a06e9edbdca294cc43fdfbfc4e80799c8292d0964239cfcbb8718cf",
    ),
    ("Windows", "arm64"): (
        "duckdb-cli-windows-arm64.zip",
        "484f1c0df9949f33c30dd81288ac28bbf751a01c61045e8ad2c03527d33e3634",
    ),
}


class InstallError(IcebergToolkitError):
    """The install failed; the message says what to do instead."""


def normalized_machine(machine: str = "") -> str:
    """``platform.machine()`` folded to "arm64" or "amd64"."""
    machine = (machine or platform.machine()).lower()
    if machine in ("arm64", "aarch64"):
        return "arm64"
    if machine in ("x86_64", "amd64"):
        return "amd64"
    return machine


def asset_for(system: str = "", machine: str = "") -> tuple[str, str] | None:
    """The (asset name, sha256) for this platform, or None when unsupported."""
    return ASSETS.get((system or platform.system(), normalized_machine(machine)))


def download_url(asset_name: str) -> str:
    """Where the pinned release serves ``asset_name``."""
    return f"https://github.com/duckdb/duckdb/releases/download/{RELEASE_TAG}/{asset_name}"


def prefer_pip(system: str = "") -> bool:
    """Whether pip-into-QGIS-Python is worth trying on this platform.

    Not on macOS: the official QGIS builds' library validation refuses
    wheels signed by anyone else, so a pip install succeeds and then
    cannot be imported.
    """
    return (system or platform.system()) != "Darwin"


# -- the pip strategy ---------------------------------------------------


def add_user_site_packages() -> None:
    """Put the pip --user site-packages dir on sys.path, ahead of QGIS's own.

    QGIS on Windows and macOS can start Python without it, so a DuckDB
    that pip reported as installed still could not be imported
    (gpq_downloader #75, #123).
    """
    import site

    try:
        user_site = site.getusersitepackages()
    except Exception:  # noqa: BLE001 - any failure just means nothing to add
        return
    if user_site and Path(user_site).is_dir() and user_site not in sys.path:
        site.addsitedir(user_site)
        # addsitedir appends, so an older DuckDB in QGIS's own
        # site-packages would still win. Match normal Python's order.
        if user_site in sys.path:
            sys.path.remove(user_site)
            sys.path.insert(1, user_site)


def python_executable() -> str:
    """The Python interpreter QGIS runs, to call pip with.

    Inside QGIS, ``sys.executable`` is often the QGIS binary itself.
    """
    executable = Path(sys.executable)
    prefix = Path(sys.exec_prefix)
    candidates: list[Path] = []
    if executable.name.lower().startswith("python"):
        candidates.append(executable)
    exe_dir = executable.parent
    if platform.system() == "Windows":
        candidates += [
            prefix / "python.exe",
            exe_dir / "python.exe",
            exe_dir / "python3.exe",
        ]
    else:
        version = f"python{sys.version_info.major}.{sys.version_info.minor}"
        candidates += [
            exe_dir / version,  # QGIS.app/Contents/MacOS/python3.12
            exe_dir / "python3",
            prefix / "bin" / version,
            prefix / "bin" / "python3",
            exe_dir / "bin" / "python3",
            exe_dir / ".." / "Resources" / "python" / "bin" / "python3",
        ]
    for path in candidates:
        if path.is_file():
            return str(path)
    return sys.executable


def pip_command(python: str, *, in_venv: bool | None = None) -> list[str]:
    """The pip invocation that installs the wheel for ``python``."""
    if in_venv is None:
        # --user fails inside a venv-based QGIS (some Linux distros, conda)
        in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    user_flag = [] if in_venv else ["--user"]
    return [python, "-m", "pip", "install", *user_flag, "--upgrade", PIP_SPEC]


def run_pip() -> tuple[bool, str]:
    """Run pip in this process (call from a worker task); (ok, output)."""
    command = pip_command(python_executable())
    creationflags = 0
    if platform.system() == "Windows":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        # Every argument comes from this module's constants and an
        # interpreter path derived from sys.executable; no shell, and
        # nothing a user types reaches it.
        done = subprocess.run(  # noqa: S603 # nosec B603
            command,
            capture_output=True,
            text=True,
            timeout=900,
            check=False,
            creationflags=creationflags,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, str(error)
    return done.returncode == 0, (done.stdout or "") + (done.stderr or "")


def pip_failure_advice(output: str) -> str:
    """What to tell the user after pip failed, based on what pip printed."""
    if "externally-managed-environment" in output:
        return (
            "Your system Python is managed by the operating system, so pip "
            "may not install into it. The plugin will use its own duckdb "
            "binary instead; to use the faster in-process backend, run: "
            "pip install --user --break-system-packages 'duckdb>=2.0'"
        )
    if "No module named pip" in output:
        return "This QGIS has no pip; the plugin will use its own duckdb binary instead."
    return "pip could not install DuckDB; the plugin will use its own duckdb binary instead."


# -- the download strategy ----------------------------------------------


def cli_binary_name(system: str = "") -> str:
    """What the duckdb CLI binary is called on this platform."""
    return "duckdb.exe" if (system or platform.system()) == "Windows" else "duckdb"


def managed_dir() -> Path:
    """Where this plugin keeps the binaries it installed (needs QGIS)."""
    from qgis.core import QgsApplication

    return Path(QgsApplication.qgisSettingsDirPath()) / "iceberg_toolkit" / "bin"


def managed_cli_path() -> str:
    """The plugin-installed duckdb CLI, or "" outside QGIS."""
    try:
        return str(managed_dir() / cli_binary_name())
    except ImportError:
        return ""


def _open_stream(url: str) -> IO[bytes]:
    if not url.startswith("https://"):  # tests swap this function out instead
        raise InstallError(f"refusing non-https download: {url}")
    return urllib.request.urlopen(url, timeout=120)  # noqa: S310 # nosec B310


def download_cli(
    dest_dir: Path,
    system: str = "",
    machine: str = "",
    progress: Callable[[float], None] | None = None,
) -> Path:
    """Download, verify, and unpack the pinned duckdb CLI into ``dest_dir``.

    Returns the path of the installed binary.

    Raises:
        InstallError: unsupported platform, download failure, or a
            checksum that does not match the pinned release.
    """
    asset = asset_for(system, machine)
    if asset is None:
        raise InstallError(
            f"No duckdb build is published for {system or platform.system()}/"
            f"{normalized_machine(machine)}. Install duckdb >= 2.0 yourself "
            "(duckdb.org/install) and point the plugin at it."
        )
    asset_name, expected_sha = asset
    dest_dir.mkdir(parents=True, exist_ok=True)
    binary = dest_dir / cli_binary_name(system)
    with tempfile.TemporaryDirectory(dir=dest_dir, prefix="download_") as folder:
        archive = Path(folder) / asset_name
        _fetch(download_url(asset_name), archive, expected_sha, progress)
        extracted = _extract_binary(archive, Path(folder), cli_binary_name(system))
        extracted.chmod(0o755)
        extracted.replace(binary)
    return binary


def _fetch(
    url: str, target: Path, expected_sha: str, progress: Callable[[float], None] | None
) -> None:
    digest = hashlib.sha256()
    try:
        with _open_stream(url) as stream, target.open("wb") as out:
            total = int(getattr(stream, "headers", {}).get("Content-Length") or 0)
            done = 0
            while True:
                chunk = stream.read(1024 * 256)
                if not chunk:
                    break
                digest.update(chunk)
                out.write(chunk)
                done += len(chunk)
                if progress is not None and total:
                    progress(done / total)
    except OSError as error:
        raise InstallError(f"Could not download {url}: {error}") from error
    if digest.hexdigest() != expected_sha:
        raise InstallError(
            f"Checksum mismatch for {url}: expected {expected_sha}, "
            f"got {digest.hexdigest()}. Not installing it."
        )


def _extract_binary(archive: Path, folder: Path, member: str) -> Path:
    """Pull just ``member`` out of the verified archive, by its exact name."""
    target = folder / ("extracted-" + member)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zipped, zipped.open(member) as src:
            _copy_stream(src, target)
    else:
        with tarfile.open(archive, "r:gz") as tarred:
            source = tarred.extractfile(member)
            if source is None:
                raise InstallError(f"{archive.name} holds no file named {member}")
            with source as src:
                _copy_stream(src, target)
    return target


def _copy_stream(source: IO[bytes], target: Path) -> None:
    with target.open("wb") as out:
        shutil.copyfileobj(source, out)


# -- orchestration ------------------------------------------------------


def install(
    managed: Path, progress: Callable[[float], None] | None = None
) -> tuple[duckdb_env.Backend, str]:
    """Install a backend the best way for this platform; (backend, notes).

    Call from a worker task. Tries pip into QGIS's Python where that can
    work, and falls back to (or starts with) the verified CLI download.

    Raises:
        InstallError: nothing could be installed; the message says why.
    """
    notes = ""
    if prefer_pip():
        ok, output = run_pip()
        if ok:
            importlib.invalidate_caches()
            add_user_site_packages()
            backend = duckdb_env.probe_inprocess()
            if backend is not None:
                return backend, notes
            notes = "pip installed duckdb but QGIS could not import it; "
        else:
            notes = pip_failure_advice(output) + " "
    binary = download_cli(managed, progress=progress)
    version = duckdb_env.cli_version(str(binary))
    if version < duckdb_env.MIN_VERSION:
        raise InstallError(
            notes + f"Installed {binary} but it did not run correctly. "
            "Install duckdb >= 2.0 yourself (duckdb.org/install) and point "
            "the plugin at it."
        )
    return duckdb_env.Backend(kind="cli", version=version, cli_path=str(binary)), notes
