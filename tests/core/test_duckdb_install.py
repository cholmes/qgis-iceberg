"""The installer's logic tests headless; only pip and QGIS paths need more."""

from __future__ import annotations

import hashlib
import io
import tarfile
import zipfile

import pytest

from iceberg_toolkit.qgis_io import duckdb_install


def test_normalizes_machine_names():
    assert duckdb_install.normalized_machine("aarch64") == "arm64"
    assert duckdb_install.normalized_machine("ARM64") == "arm64"
    assert duckdb_install.normalized_machine("x86_64") == "amd64"
    assert duckdb_install.normalized_machine("AMD64") == "amd64"
    assert duckdb_install.normalized_machine("riscv64") == "riscv64"


def test_knows_an_asset_for_each_supported_platform():
    for system, machine in (
        ("Darwin", "arm64"),
        ("Darwin", "x86_64"),
        ("Linux", "x86_64"),
        ("Linux", "aarch64"),
        ("Windows", "AMD64"),
        ("Windows", "ARM64"),
    ):
        name, sha = duckdb_install.asset_for(system, machine)
        assert duckdb_install.RELEASE_TAG in duckdb_install.download_url(name)
        assert len(sha) == 64


def test_has_no_asset_for_unknown_platforms():
    assert duckdb_install.asset_for("Plan9", "mips") is None


def test_prefers_pip_everywhere_but_macos():
    assert duckdb_install.prefer_pip("Linux")
    assert duckdb_install.prefer_pip("Windows")
    assert not duckdb_install.prefer_pip("Darwin")


def test_pip_command_uses_user_flag_outside_venvs():
    command = duckdb_install.pip_command("/usr/bin/python3", in_venv=False)
    assert "--user" in command
    assert command[-1] == duckdb_install.PIP_SPEC
    assert "--user" not in duckdb_install.pip_command("/usr/bin/python3", in_venv=True)


def test_pip_failure_advice_recognizes_the_common_failures():
    assert "break-system-packages" in duckdb_install.pip_failure_advice(
        "error: externally-managed-environment"
    )
    assert "no pip" in duckdb_install.pip_failure_advice("No module named pip")
    assert "own duckdb binary" in duckdb_install.pip_failure_advice("disk full")


def test_python_executable_returns_an_existing_or_fallback_path():
    assert duckdb_install.python_executable()


def test_cli_binary_name_per_platform():
    assert duckdb_install.cli_binary_name("Windows") == "duckdb.exe"
    assert duckdb_install.cli_binary_name("Linux") == "duckdb"


def test_managed_cli_path_is_empty_without_qgis():
    assert duckdb_install.managed_cli_path() == ""


def test_refuses_non_https_downloads():
    with pytest.raises(duckdb_install.InstallError, match="non-https"):
        duckdb_install._open_stream("http://example.com/duckdb.tar.gz")  # noqa: SLF001


def _targz_with(member: str, payload: bytes) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
        info = tarfile.TarInfo(member)
        info.size = len(payload)
        bundle.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


def _zip_with(member: str, payload: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr(member, payload)
    return buffer.getvalue()


def _serve(monkeypatch, key, asset_name, archive: bytes, sha=None):
    monkeypatch.setitem(
        duckdb_install.ASSETS,
        key,
        (asset_name, sha or hashlib.sha256(archive).hexdigest()),
    )
    monkeypatch.setattr(duckdb_install, "_open_stream", lambda url: io.BytesIO(archive))


def test_download_cli_unpacks_a_verified_targz(tmp_path, monkeypatch):
    archive = _targz_with("duckdb", b"#!/bin/sh\necho ok\n")
    _serve(monkeypatch, ("Linux", "amd64"), "duckdb-cli-linux-amd64.tar.gz", archive)
    binary = duckdb_install.download_cli(tmp_path, system="Linux", machine="amd64")
    assert binary == tmp_path / "duckdb"
    assert binary.read_bytes().startswith(b"#!/bin/sh")
    assert binary.stat().st_mode & 0o111


def test_download_cli_unpacks_a_verified_zip(tmp_path, monkeypatch):
    archive = _zip_with("duckdb.exe", b"MZ fake")
    _serve(monkeypatch, ("Windows", "amd64"), "duckdb-cli-windows-amd64.zip", archive)
    binary = duckdb_install.download_cli(tmp_path, system="Windows", machine="amd64")
    assert binary == tmp_path / "duckdb.exe"
    assert binary.read_bytes() == b"MZ fake"


def test_download_cli_refuses_a_bad_checksum(tmp_path, monkeypatch):
    archive = _targz_with("duckdb", b"evil")
    _serve(monkeypatch, ("Linux", "amd64"), "duckdb-cli-linux-amd64.tar.gz", archive, sha="0" * 64)
    with pytest.raises(duckdb_install.InstallError, match="Checksum mismatch"):
        duckdb_install.download_cli(tmp_path, system="Linux", machine="amd64")
    assert not (tmp_path / "duckdb").exists()


def test_download_cli_refuses_unknown_platforms(tmp_path):
    with pytest.raises(duckdb_install.InstallError, match="No duckdb build"):
        duckdb_install.download_cli(tmp_path, system="Plan9", machine="mips")


def test_download_cli_reports_progress(tmp_path, monkeypatch):
    archive = _targz_with("duckdb", b"x" * 1_000_000)

    class _Stream(io.BytesIO):
        headers = {"Content-Length": str(len(archive))}  # noqa: RUF012

    _serve(monkeypatch, ("Linux", "amd64"), "a.tar.gz", archive)
    monkeypatch.setattr(duckdb_install, "_open_stream", lambda url: _Stream(archive))
    seen: list[float] = []
    duckdb_install.download_cli(tmp_path, system="Linux", machine="amd64", progress=seen.append)
    assert seen
    assert seen[-1] == pytest.approx(1.0)
